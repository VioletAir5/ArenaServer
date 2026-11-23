/** @file
 * @brief Owns bounded RPC operations on one strand without owning
 * threads.
 */
#include "rpc/Client.h"
#include "runtime/TimerCancellation.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <cstdint>
#include <limits>
#include <mutex>
#include <stdexcept>
#include <string_view>
#include <unordered_map>
#include <utility>

#include <boost/asio/post.hpp>
#include <boost/asio/read.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/strand.hpp>
#include <boost/asio/write.hpp>

#include "Diagnostics.h"
#include "RequestContract.h"
#include "security/SecureErase.h"

namespace arena::internal_rpc
{
namespace detail
{
using Clock = std::chrono::steady_clock;
using Strand = boost::asio::strand<boost::asio::any_io_executor>;
using Tcp = boost::asio::ip::tcp;

struct ClientConnection;
struct ClientCounters
{
    std::atomic<std::size_t> calls{0}, connections{0}, idle{0},
        idleHandlers{0};
    std::atomic<std::uint64_t> opened{0}, reused{0},
        connectionOverloads{0};
};

struct ClientState
{
    ClientState(
        boost::asio::any_io_executor executor,
        Tcp::endpoint target,
        std::size_t limit,
        std::shared_ptr<logging::StructuredLog> diagnostics,
        Client::Config config,
        std::shared_ptr<arena::metrics::Registry> metrics
    )
        : executor(boost::asio::make_strand(std::move(executor)))
        , endpoint(std::move(target))
        , maximum(limit)
        , config(config)
        , diagnostics(std::move(diagnostics))
        , metrics(std::move(metrics))
        , traceSource(
              this->diagnostics ? &logging::processTraceSource()
                                : nullptr
          )
    {
    }
    /// Every socket, timer and accepted callback runs on this strand.
    Strand executor;
    Tcp::endpoint endpoint;
    const std::size_t maximum;
    const Client::Config config;
    const std::shared_ptr<ClientCounters>
        counters = std::make_shared<ClientCounters>();
    /// Only the strand mutates the globally bounded idle cache.
    std::vector<std::shared_ptr<ClientConnection>> idle;
    /// Strong optional logger ownership for accepted operation
    /// handoff.
    const std::shared_ptr<logging::StructuredLog> diagnostics;
    /// Optional metric observation does not require a logging source.
    const std::shared_ptr<arena::metrics::Registry> metrics;
    /// Process-owned source qualified during construction, never
    /// lazily in callbacks.
    logging::TraceSource* const traceSource;
    /// Only admission and registry removal require cross-thread
    /// locking.
    mutable std::mutex mutex;
    std::unordered_map<std::uint64_t, std::shared_ptr<Operation>>
        operations;
    std::uint64_t sequence{0};
    bool accepting{true};
    std::atomic<bool> stopProcessed{false};
};

/** @brief Owns one socket lease; checkout drains both idle handlers
 * before a write. */
struct ClientConnection
    : std::enable_shared_from_this<ClientConnection>
{
    ClientConnection(
        const std::shared_ptr<ClientState>& owner,
        Tcp::endpoint endpoint,
        std::uint32_t version,
        std::string caller,
        std::string target
    )
        : owner(owner)
        , counters(owner->counters)
        , socket(owner->executor)
        , timer(owner->executor)
        , endpoint(endpoint)
        , version(version)
        , caller(std::move(caller))
        , target(std::move(target))
    {
        ++counters->connections;
    }
    ~ClientConnection()
    {
        --counters->connections;
    }
    bool matches(
        Tcp::endpoint other,
        std::uint32_t profile,
        const std::string& from,
        const std::string& to
    ) const
    {
        return endpoint == other && version == profile &&
               caller == from && target == to;
    }
    void removeIdle()
    {
        if (!idle)
            return;
        idle = false;
        --counters->idle;
        if (const auto state = owner.lock())
            std::erase(state->idle, shared_from_this());
    }
    void close()
    {
        closed = true;
        removeIdle();
        waiting.reset();
        boost::system::error_code ignored;
        arena::runtime::cancelTimer(timer, ignored);
        socket.cancel(ignored);
        socket.close(ignored);
    }
    void cache();
    void checkout(const std::shared_ptr<Operation>&);
    void retired(bool poison);

    std::weak_ptr<ClientState> owner;
    const std::shared_ptr<ClientCounters> counters;
    Tcp::socket socket;
    boost::asio::steady_timer timer;
    const Tcp::endpoint endpoint;
    const std::uint32_t version;
    const std::string caller, target;
    /// At most one operation waits for this socket's own canceled
    /// idle callbacks.
    std::weak_ptr<Operation> waiting;
    char idleProbe{};
    Clock::time_point idleExpiresAt{};
    std::size_t idlePending{0};
    bool idle{false}, closed{false};
};

struct Operation : std::enable_shared_from_this<Operation>
{
    Operation(
        const std::shared_ptr<ClientState>& owner,
        const arena::rpc::Request& request,
        Tcp::endpoint target,
        Clock::time_point deadline,
        Client::Completion completion,
        RpcTrace trace,
        std::shared_ptr<const void> physicalLifetime
    )
        : physicalLifetime(std::move(physicalLifetime))
        , state(owner)
        , executor(owner->executor)
        , counters(owner->counters)
        , timer(executor)
        , endpoint(std::move(target))
        , deadline(deadline)
        , requestId(request.request_id())
        , correlationId(request.correlation_id())
        , version(request.protocol_version())
        , caller(request.caller_service())
        , target(request.target_service())
        , completion(std::move(completion))
        , trace(std::move(trace))
    {
        const auto size = static_cast<std::uint32_t>(
            request.ByteSizeLong()
        );
        outbound.resize(4 + size);
        for (unsigned i = 0; i != 4; ++i)
            outbound[i] = static_cast<char>(size >> (24 - 8 * i));
        try
        {
            if (!request.SerializeToArray(
                    outbound.data() + 4,
                    static_cast<int>(size)
                ))
                throw std::runtime_error("RPC serialization failed");
        }
        catch (...)
        {
            arena::security::eraseSecret(outbound);
            throw;
        }
        ++counters->calls;
    }

    ~Operation()
    {
        arena::security::eraseSecret(outbound);
        arena::security::eraseSecret(inbound);
        --counters->calls;
    }

    void cancel()
    {
        if (cancelRequested.exchange(true))
            return;
        boost::asio::post(
            executor,
            [self = shared_from_this()]
            { self->finish(arena::rpc::CANCELLED); }
        );
    }

    bool interrupted()
    {
        if (finished)
            return true;
        if (cancelRequested.load())
        {
            finish(arena::rpc::CANCELLED);
            return true;
        }
        if (Clock::now() >= deadline)
        {
            finish(arena::rpc::DEADLINE_EXCEEDED);
            return true;
        }
        return false;
    }

    template <class Action> void advance(Action action)
    {
        if (interrupted())
            return;
        try
        {
            action();
        }
        catch (...)
        {
            finish(arena::rpc::INTERNAL);
        }
    }

    void start()
    {
        advance(
            [this]
            {
                timer.expires_at(deadline);
                timer.async_wait(
                    [self = shared_from_this()](auto error)
                    {
                        if (!error)
                            self->finish(
                                self->cancelRequested.load()
                                    ? arena::rpc::CANCELLED
                                    : arena::rpc::DEADLINE_EXCEEDED
                            );
                    }
                );
                const auto owner = state.lock();
                if (!owner)
                    return finish(arena::rpc::CANCELLED);
                for (auto index = owner->idle.size(); index; --index)
                {
                    const auto pooled = owner->idle[index - 1];
                    // Selection on this strand grants the lease.
                    // A queued idle timer cannot decide eligibility.
                    if (Clock::now() >= pooled->idleExpiresAt)
                    {
                        pooled->close();
                        continue;
                    }
                    if (pooled->matches(
                            endpoint,
                            version,
                            caller,
                            target
                        ))
                    {
                        connection = pooled;
                        connection->checkout(shared_from_this());
                        return;
                    }
                }
                if (owner->config.maxIdleConnections &&
                    counters->connections.load() >=
                        owner->maximum +
                            owner->config.maxIdleConnections)
                {
                    counters->connectionOverloads.fetch_add(
                        1,
                        std::memory_order_relaxed
                    );
                    return finish(arena::rpc::OVERLOADED);
                }
                connection = std::make_shared<ClientConnection>(
                    owner,
                    endpoint,
                    version,
                    caller,
                    target
                );
                ++counters->opened;
                connection->socket.async_connect(
                    endpoint,
                    [self = shared_from_this()](auto error)
                    {
                        self->advance(
                            [&]
                            {
                                if (error)
                                    self->transportFailure();
                                else
                                    self->write();
                            }
                        );
                    }
                );
            }
        );
    }

    void write()
    {
        advance(
            [this]
            {
                // Once a write is admitted, transport failure is
                // ambiguous and never retried.
                sent = true;
                boost::asio::async_write(
                    connection->socket,
                    boost::asio::buffer(outbound),
                    [self = shared_from_this(
                     )](auto error, std::size_t)
                    {
                        self->advance(
                            [&]
                            {
                                if (error)
                                    self->transportFailure();
                                else
                                    self->readHeader();
                            }
                        );
                    }
                );
            }
        );
    }

    void readHeader()
    {
        // No write references remain after async_write completion.
        arena::security::eraseSecret(outbound);
        std::string{}.swap(outbound);
        boost::asio::async_read(
            connection->socket,
            boost::asio::buffer(header),
            [self = shared_from_this()](auto error, std::size_t)
            {
                self->advance(
                    [&]
                    {
                        if (error)
                        {
                            self->transportFailure();
                            return;
                        }
                        std::uint32_t size = 0;
                        for (const auto byte : self->header)
                            size = (size << 8) | byte;
                        if (!size || size > Client::maxFrame)
                        {
                            self->finish(arena::rpc::INTERNAL);
                            return;
                        }
                        self->inbound.resize(size);
                        self->readBody();
                    }
                );
            }
        );
    }

    void readBody()
    {
        boost::asio::async_read(
            connection->socket,
            boost::asio::buffer(inbound),
            [self = shared_from_this()](auto error, std::size_t)
            {
                self->advance(
                    [&]
                    {
                        if (error)
                        {
                            self->transportFailure();
                            return;
                        }
                        arena::rpc::Response response;
                        if (!response.ParseFromArray(
                                self->inbound.data(),
                                static_cast<int>(self->inbound.size())
                            ) ||
                            response.request_id() !=
                                self->requestId ||
                            response.correlation_id() !=
                                self->correlationId ||
                            !arena::rpc::Status_IsValid(
                                response.status()
                            ))
                        {
                            self->finish(arena::rpc::INTERNAL);
                            return;
                        }
                        if (response.protocol_version() !=
                                self->version &&
                            !(response.protocol_version() ==
                                  protocolVersion &&
                              response.status() ==
                                  arena::rpc::INCOMPATIBLE_VERSION))
                        {
                            self->finish(
                                arena::rpc::INCOMPATIBLE_VERSION
                            );
                            return;
                        }
                        if (response.status() == arena::rpc::OK ||
                            response.status() ==
                                arena::rpc::OUTCOME_UNKNOWN ||
                            response.status() ==
                                arena::rpc::INCOMPATIBLE_VERSION ||
                            response.status() ==
                                arena::rpc::CALL_CYCLE)
                            response.set_retryable(false);
                        const bool reusable = response.keep_alive() &&
                                              response.status() ==
                                                  arena::rpc::OK;
                        self->complete(std::move(response), reusable);
                    }
                );
            }
        );
    }

    void transportFailure()
    {
        finish(
            sent ? arena::rpc::OUTCOME_UNKNOWN
                 : arena::rpc::UNAVAILABLE,
            !sent
        );
    }

    void finish(arena::rpc::Status status, bool retryable = false)
    {
        if (finished)
            return;
        arena::rpc::Response response;
        response.set_request_id(requestId);
        response.set_correlation_id(correlationId);
        response.set_status(status);
        response.set_protocol_version(version);
        response.set_retryable(retryable);
        complete(std::move(response));
    }

    void
    complete(arena::rpc::Response response, bool reusable = false)
    {
        if (finished)
            return;
        finished = true;
        boost::system::error_code ignored;
        arena::runtime::cancelTimer(timer, ignored);
        const auto owner = state.lock();
        bool cache = false;
        if (owner)
        {
            std::lock_guard lock(owner->mutex);
            owner->operations.erase(requestId);
            cache = reusable && owner->accepting &&
                    owner->config.maxIdleConnections;
        }
        if (connection)
        {
            if (cache)
            {
                // No data I/O remains after the complete validated
                // response frame.
                arena::security::eraseSecret(outbound);
                arena::security::eraseSecret(inbound);
                std::string{}.swap(outbound);
                std::string{}.swap(inbound);
                try
                {
                    connection->cache();
                }
                catch (...)
                {
                    connection->close();
                }
                connection.reset();
            }
            else
                connection->close();
        }
        // Failed/canceled buffers and their closed socket owner stay
        // charged until the operation's final callback retires.
        trace.finish(response.status(), response.retryable());
        auto callback = std::move(completion);
        try
        {
            callback(std::move(response));
        }
        catch (...)
        {
            // User callbacks cannot unwind through unrelated socket
            // handlers.
        }
    }

    /// Declared first so every Operation member is destroyed before
    /// this caller-owned physical credit is released.
    const std::shared_ptr<const void> physicalLifetime;
    /// Weak back-reference prevents registry/operation retention
    /// cycles.
    std::weak_ptr<ClientState> state;
    Strand executor;
    const std::shared_ptr<ClientCounters> counters;
    std::shared_ptr<ClientConnection> connection;
    boost::asio::steady_timer timer;
    Tcp::endpoint endpoint;
    Clock::time_point deadline;
    std::uint64_t requestId;
    std::string correlationId;
    /// Expected negotiated service profile; zero is the existing
    /// Storage profile.
    std::uint32_t version;
    const std::string caller, target;
    Client::Completion completion;
    /// Once-only request/result gate; owner strand after
    /// construction.
    RpcTrace trace;
    std::string outbound, inbound;
    std::array<unsigned char, 4> header{};
    /// Cancellation can be requested before the strand starts this
    /// operation.
    std::atomic<bool> cancelRequested{false};
    /// Only the strand observes transport progress and completion.
    bool sent{false}, finished{false};
};
void ClientConnection::cache()
{
    const auto state = owner.lock();
    if (!state || closed)
        return close();
    while (state->idle.size() >= state->config.maxIdleConnections)
        state->idle.front()->close();
    state->idle.push_back(shared_from_this());
    idle = true;
    ++counters->idle;
    idleExpiresAt = Clock::now() + state->config.idleTimeout;
    timer.expires_at(idleExpiresAt);
    ++idlePending;
    ++counters->idleHandlers;
    try
    {
        timer.async_wait(
            [self = shared_from_this()](auto error)
            {
                // TTL bounds idle eligibility, not a new call's
                // deadline after its lease has already been granted.
                self->retired(!error && self->idle);
            }
        );
    }
    catch (...)
    {
        --idlePending;
        --counters->idleHandlers;
        throw;
    }
    ++idlePending;
    ++counters->idleHandlers;
    try
    {
        // A read-ready notification can outlive the frame that
        // triggered it. Peek until data, EOF, error or cancellation.
        socket.async_receive(
            boost::asio::buffer(&idleProbe, 1),
            Tcp::socket::message_peek,
            [self = shared_from_this()](auto error, std::size_t bytes)
            {
                self->idleProbe = 0;
                self->retired(
                    bytes != 0 ||
                    error != boost::asio::error::operation_aborted
                );
            }
        );
    }
    catch (...)
    {
        --idlePending;
        --counters->idleHandlers;
        throw;
    }
}
void ClientConnection::checkout(
    const std::shared_ptr<Operation>& operation
)
{
    removeIdle();
    waiting = operation;
    boost::system::error_code ignored;
    arena::runtime::cancelTimer(timer, ignored);
    socket.cancel(ignored);
    if (!idlePending)
        retired(false);
}
void ClientConnection::retired(bool poison)
{
    if (idlePending)
    {
        --idlePending;
        --counters->idleHandlers;
    }
    if (poison)
    {
        const auto operation = waiting.lock();
        close();
        if (operation)
            operation->advance([&] { operation->transportFailure(); }
            );
        return;
    }
    if (idlePending)
        return;
    const auto operation = waiting.lock();
    waiting.reset();
    if (!operation)
        return;
    operation->advance(
        [&]
        {
            if (closed)
                operation->transportFailure();
            else
            {
                ++counters->reused;
                operation->write();
            }
        }
    );
}
} // namespace detail

Call::Call(std::weak_ptr<detail::Operation> operation)
    : m_operation(std::move(operation))
{
}

void Call::cancel() const
{
    if (const auto operation = m_operation.lock())
        operation->cancel();
}

Client::Client(
    boost::asio::any_io_executor executor,
    boost::asio::ip::tcp::endpoint endpoint,
    std::size_t maxInflight,
    std::shared_ptr<logging::StructuredLog> diagnostics,
    Config config,
    std::shared_ptr<arena::metrics::Registry> metrics
)
{
    const auto address = endpoint.address();
    if (!endpoint.port() ||
        !(address == boost::asio::ip::address_v4::loopback() ||
          address == boost::asio::ip::address_v6::loopback()) ||
        !maxInflight || maxInflight > 4096)
        throw std::invalid_argument(
            "invalid internal RPC endpoint or limit"
        );
    if (config.maxIdleConnections &&
        (config.maxIdleConnections > maxInflight ||
         config.idleTimeout < std::chrono::milliseconds(1) ||
         config.idleTimeout > std::chrono::seconds(1)))
        throw std::invalid_argument(
            "invalid bounded RPC connection cache"
        );
    m_state = std::make_shared<detail::ClientState>(
        std::move(executor),
        std::move(endpoint),
        maxInflight,
        std::move(diagnostics),
        config,
        std::move(metrics)
    );
}

Client::~Client() noexcept
{
    try
    {
        stop();
    }
    catch (...)
    {
        // Allocation failure cannot make a destructor throw. Existing
        // finite deadlines still settle operations when the executor
        // is pumped.
    }
}

std::expected<Call, arena::rpc::Status> Client::call(
    arena::rpc::Request request,
    Options options,
    Completion completion
)
{
    return call(
        std::move(request),
        std::move(options),
        std::move(completion),
        {}
    );
}

std::expected<Call, arena::rpc::Status> Client::call(
    arena::rpc::Request request,
    Options options,
    Completion completion,
    std::shared_ptr<const void> physicalLifetime
)
{
    struct RequestCleanup
    {
        arena::rpc::Request& request;
        ~RequestCleanup() noexcept
        {
            if (!request.payload().empty())
                arena::security::eraseSecret(*request.mutable_payload(
                ));
            if (!request.service_token().empty())
                arena::security::eraseSecret(
                    *request.mutable_service_token()
                );
        }
    } cleanup{request};
    detail::RpcTrace trace(
        m_state->diagnostics,
        m_state->traceSource,
        options.context ? options.context->correlationId
                        : request.correlation_id(),
        options.context.has_value() ||
            !request.correlation_id().empty(),
        m_state->metrics
    );
    const auto reject = [&](arena::rpc::Status status)
    {
        trace.finish(status);
        return std::unexpected(status);
    };
    using namespace std::chrono;
    const auto now = detail::Clock::now();
    const auto endpoint = options.endpoint.value_or(m_state->endpoint
    );
    const auto address = endpoint.address();
    if (!endpoint.port() ||
        !(address == boost::asio::ip::address_v4::loopback() ||
          address == boost::asio::ip::address_v6::loopback()))
        return reject(arena::rpc::INVALID_ARGUMENT);
    if (!completion || options.timeout <= milliseconds::zero() ||
        options.timeout > seconds(30) ||
        !detail::validMethod(request.method()) ||
        request.idempotency_key().size() > 128 ||
        request.service_token().size() > 256 ||
        (options.context &&
         !detail::validCorrelation(options.context->correlationId)) ||
        request.ByteSizeLong() > maxFrame)
        return reject(arena::rpc::INVALID_ARGUMENT);
    if (const auto error = detail::prepareClientRequestContext(
            request,
            options
        ))
        return reject(*error);
    auto deadline = now + options.timeout;
    if (options.context)
    {
        deadline = std::min(deadline, options.context->deadline);
        request.set_correlation_id(options.context->correlationId);
    }
    if (deadline <= now)
        return reject(arena::rpc::DEADLINE_EXCEEDED);
    const auto owner = m_state;
    std::lock_guard lock(owner->mutex);
    if (!owner->accepting)
        return reject(arena::rpc::UNAVAILABLE);
    if (owner->operations.size() >= owner->maximum ||
        (owner->config.maxIdleConnections &&
         owner->counters->calls.load() >= owner->maximum))
        return reject(arena::rpc::OVERLOADED);
    if (owner->sequence == std::numeric_limits<std::uint64_t>::max())
        return reject(arena::rpc::INTERNAL);
    const auto id = ++owner->sequence;
    request.set_request_id(id);
    request.set_keep_alive(owner->config.maxIdleConnections != 0);
    trace.start(id);
    if (request.correlation_id().empty())
    {
        if (!options.context && !trace.correlation().empty())
            request.set_correlation_id(std::string(trace.correlation()
            ));
        else
            request.set_correlation_id("rpc-" + std::to_string(id));
    }
    if (!detail::validCorrelation(request.correlation_id()))
        return reject(arena::rpc::INVALID_ARGUMENT);

    if (const auto error = detail::setRequestDeadline(
            request,
            deadline
        ))
        return reject(*error);
    if (request.ByteSizeLong() > maxFrame)
        return reject(arena::rpc::INVALID_ARGUMENT);
    auto operation = std::make_shared<detail::Operation>(
        owner,
        request,
        endpoint,
        deadline,
        std::move(completion),
        std::move(trace),
        std::move(physicalLifetime)
    );
    owner->operations.emplace(id, operation);
    try
    {
        boost::asio::post(
            owner->executor,
            [operation] { operation->start(); }
        );
    }
    catch (...)
    {
        owner->operations.erase(id);
        return reject(arena::rpc::INTERNAL);
    }
    return Call(operation);
}

void Client::stop()
{
    const auto owner = m_state;
    std::lock_guard lock(owner->mutex);
    if (!owner->accepting)
        return;
    owner->accepting = false;
    for (const auto& [id, operation] : owner->operations)
    {
        (void)id;
        operation->cancelRequested.store(true);
    }
    boost::asio::post(
        owner->executor,
        [owner]
        {
            std::unordered_map<
                std::uint64_t,
                std::shared_ptr<detail::Operation>>
                abandoned;
            {
                std::lock_guard lock(owner->mutex);
                abandoned.swap(owner->operations);
            }
            while (!owner->idle.empty())
                owner->idle.front()->close();
            for (const auto& [id, operation] : abandoned)
            {
                (void)id;
                operation->finish(arena::rpc::CANCELLED);
            }
            abandoned.clear();
            owner->stopProcessed.store(true);
        }
    );
}

std::size_t Client::inflight() const
{
    std::lock_guard lock(m_state->mutex);
    return m_state->operations.size();
}
std::uint64_t Client::connectionOverloads() const noexcept
{
    return m_state->counters->connectionOverloads.load(
        std::memory_order_relaxed
    );
}

Client::Stats Client::stats() const
{
    const auto owner = m_state;
    std::lock_guard lock(owner->mutex);
    const auto& c = *owner->counters;
    return Stats{
        owner->operations.size(),
        c.calls.load(),
        c.idle.load(),
        c.connections.load(),
        c.idleHandlers.load(),
        c.opened.load(),
        c.reused.load(),
        !owner->accepting,
        !owner->accepting && owner->stopProcessed.load() &&
            owner->operations.empty() && !c.calls.load() &&
            !c.connections.load() && !c.idleHandlers.load()};
}
} // namespace arena::internal_rpc

/** @file
 * @brief Owns bounded RPC operations on one strand without owning
 * threads.
 */
#include "rpc/Client.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <cstdint>
#include <limits>
#include <mutex>
#include <set>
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
#include "security/SecureErase.h"

namespace arena::internal_rpc
{
namespace
{
bool correlationValid(std::string_view value)
{
    if (value.empty() || value.size() > 64)
        return false;
    for (const auto c : value)
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
              (c >= '0' && c <= '9') || c == '_' || c == '-'))
            return false;
    return true;
}
bool methodValid(std::string_view value)
{
    if (value.empty() || value.size() > 64 || value.front() < 'a' ||
        value.front() > 'z')
        return false;
    for (const auto c : value)
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
              c == '_' || c == '.'))
            return false;
    return true;
}
bool serviceValid(std::string_view value)
{
    if (value.empty() || value.size() > 32 || value.front() < 'a' ||
        value.front() > 'z')
        return false;
    for (const char c : value)
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
              c == '_' || c == '-'))
            return false;
    return true;
}

/** @brief Copies the validated parent's path; a child cannot remove
 * visited owners. */
std::optional<arena::rpc::Status> prepareServicePath(
    arena::rpc::Request& request, const Options& options
)
{
    const bool versioned = request.protocol_version() ||
                           !request.caller_service().empty() ||
                           !request.target_service().empty() ||
                           request.service_path_size() ||
                           (options.context &&
                            !options.context->servicePath.empty());
    if (!versioned)
        return std::nullopt;
    if (request.protocol_version() &&
        request.protocol_version() != protocolVersion)
        return arena::rpc::INCOMPATIBLE_VERSION;
    if (!serviceValid(request.caller_service()) ||
        !serviceValid(request.target_service()))
        return arena::rpc::INVALID_ARGUMENT;
    request.set_protocol_version(protocolVersion);
    if (options.context && !options.context->servicePath.empty())
    {
        request.clear_service_path();
        for (const auto& service : options.context->servicePath)
            request.add_service_path(service);
    }
    if (request.service_path().empty())
        request.add_service_path(request.caller_service());
    if (static_cast<std::size_t>(request.service_path_size()) >=
        maxServiceHops)
        return arena::rpc::CALL_CYCLE;
    std::set<std::string> visited;
    for (const auto& service : request.service_path())
    {
        if (!serviceValid(service))
            return arena::rpc::INVALID_ARGUMENT;
        if (service == request.target_service() ||
            !visited.insert(service).second)
            return arena::rpc::CALL_CYCLE;
    }
    if (request.service_path(request.service_path_size() - 1) !=
        request.caller_service())
        return arena::rpc::INVALID_ARGUMENT;
    return std::nullopt;
}
} // namespace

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
    std::atomic<std::uint64_t> opened{0}, reused{0};
};

struct ClientState
{
    ClientState(
        boost::asio::any_io_executor executor,
        Tcp::endpoint target,
        std::size_t limit,
        std::shared_ptr<logging::StructuredLog> diagnostics,
        Client::Config config
    )
        : executor(boost::asio::make_strand(std::move(executor)))
        , endpoint(std::move(target))
        , maximum(limit)
        , config(config)
        , diagnostics(std::move(diagnostics))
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
        timer.cancel(ignored);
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
        RpcTrace trace
    )
        : state(owner)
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
                    // Expiry eligibility is absolute, even while its
                    // successful timer handler is queued behind us.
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
                connectFresh();
            }
        );
    }

    /** @brief Opens at most one fresh socket within this operation's
     * original deadline and physical connection budget. */
    void connectFresh()
    {
        advance(
            [this]
            {
                const auto owner = state.lock();
                if (!owner)
                    return finish(arena::rpc::CANCELLED);
                if (owner->config.maxIdleConnections &&
                    counters->connections.load() >=
                        owner->maximum +
                            owner->config.maxIdleConnections)
                    return finish(arena::rpc::OVERLOADED);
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

    /** @brief Replaces only a never-written checkout after its idle
     * handlers and their owning captures have retired. */
    void replaceUnsent()
    {
        advance(
            [this]
            {
                if (sent)
                    return transportFailure();
                connection.reset();
                connectFresh();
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
        timer.cancel(ignored);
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
        timer.async_wait([self = shared_from_this()](auto error)
                         { self->retired(!error); });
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
        // Readiness consumes no bytes. Success, including already
        // queued EOF/data, poisons checkout rather than silently
        // discarding an early frame byte.
        socket.async_wait(
            Tcp::socket::wait_read,
            [self = shared_from_this()](auto error) {
                self->retired(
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
    if (Clock::now() >= idleExpiresAt)
    {
        close();
        waiting = operation;
    }
    else
    {
        boost::system::error_code ignored;
        timer.cancel(ignored);
        socket.cancel(ignored);
    }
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
        // Keep the selected operation until BOTH old idle handlers
        // retire; no request has been written on this lease yet.
        waiting = operation;
    }
    if (idlePending)
        return;
    const auto operation = waiting.lock();
    waiting.reset();
    if (!operation)
        return;
    if (closed)
    {
        try
        {
            // A post runs after this final idle callback's captured
            // connection has died. replaceUnsent then drops the
            // operation's last lease before checking the N+I bound.
            boost::asio::post(
                operation->executor,
                [operation] { operation->replaceUnsent(); }
            );
        }
        catch (...)
        {
            // Keep the already armed original deadline as the
            // bounded completion fallback if this post cannot
            // allocate. The closed lease and call stay charged.
        }
        return;
    }
    operation->advance(
        [&]
        {
            ++counters->reused;
            operation->write();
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
    Config config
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
        config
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
            !request.correlation_id().empty()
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
        !methodValid(request.method()) ||
        request.idempotency_key().size() > 128 ||
        request.service_token().size() > 256 ||
        (options.context &&
         !correlationValid(options.context->correlationId)) ||
        request.ByteSizeLong() > maxFrame)
        return reject(arena::rpc::INVALID_ARGUMENT);
    if (const auto error = prepareServicePath(request, options))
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
    if (!correlationValid(request.correlation_id()))
        return reject(arena::rpc::INVALID_ARGUMENT);

    const auto admittedAt = detail::Clock::now();
    if (deadline <= admittedAt)
        return reject(arena::rpc::DEADLINE_EXCEEDED);
    const auto remaining = ceil<milliseconds>(deadline - admittedAt);
    const auto unixNow = duration_cast<milliseconds>(
                             system_clock::now().time_since_epoch()
    )
                             .count();
    if (unixNow < 0)
        return reject(arena::rpc::INTERNAL);
    request.set_deadline_unix_ms(
        static_cast<std::uint64_t>(unixNow + remaining.count())
    );
    if (request.ByteSizeLong() > maxFrame)
        return reject(arena::rpc::INVALID_ARGUMENT);
    auto operation = std::make_shared<detail::Operation>(
        owner,
        request,
        endpoint,
        deadline,
        std::move(completion),
        std::move(trace)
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

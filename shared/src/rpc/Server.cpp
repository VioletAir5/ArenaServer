/** @file
 * @brief Serializes RPC listener, socket and actual handler ownership
 * on a strand.
 */
#include "rpc/Server.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <limits>
#include <mutex>
#include <optional>
#include <set>
#include <stdexcept>
#include <string_view>
#include <utility>
#include <vector>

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
using arena::security::eraseSecret;
using Clock = std::chrono::steady_clock;
using Tcp = boost::asio::ip::tcp;
using Strand = boost::asio::strand<boost::asio::any_io_executor>;
using namespace std::chrono_literals;

bool identity(std::string_view text)
{
    if (text.empty() || text.size() > 32 || text.front() < 'a' ||
        text.front() > 'z')
        return false;
    return std::all_of(
        text.begin(),
        text.end(),
        [](char c)
        {
            return (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
                   c == '_' || c == '-';
        }
    );
}

bool correlation(std::string_view text)
{
    return !text.empty() && text.size() <= 64 &&
           std::all_of(
               text.begin(),
               text.end(),
               [](char c)
               {
                   return (c >= 'a' && c <= 'z') ||
                          (c >= 'A' && c <= 'Z') ||
                          (c >= '0' && c <= '9') || c == '_' ||
                          c == '-';
               }
           );
}

bool method(std::string_view text)
{
    return !text.empty() && text.size() <= 64 &&
           text.front() >= 'a' && text.front() <= 'z' &&
           std::all_of(
               text.begin(),
               text.end(),
               [](char c)
               {
                   return (c >= 'a' && c <= 'z') ||
                          (c >= '0' && c <= '9') || c == '_' ||
                          c == '.';
               }
           );
}

bool secretEqual(std::string_view left, std::string_view right)
{
    unsigned difference = static_cast<unsigned>(
        left.size() ^ right.size()
    );
    for (std::size_t index = 0; index != 256; ++index)
    {
        const auto a = index < left.size()
                           ? static_cast<unsigned char>(left[index])
                           : 0;
        const auto b = index < right.size()
                           ? static_cast<unsigned char>(right[index])
                           : 0;
        difference |= a ^ b;
    }
    return difference == 0;
}

/** @brief Consumes one uint64 varint without overflow or allocation.
 */
bool takeRequestVarint(
    std::string_view& bytes, std::uint64_t& value
) noexcept
{
    value = 0;
    for (unsigned shift = 0; shift < 64; shift += 7)
    {
        if (bytes.empty())
            return false;
        const auto byte = static_cast<unsigned char>(bytes.front());
        bytes.remove_prefix(1);
        if (shift == 63 && byte > 1)
            return false;
        value |= std::uint64_t(byte & 127) << shift;
        if (!(byte & 128))
            return true;
    }
    return false;
}

/** @brief Bounds flat Request allocation before protobuf sees raw
 * bytes. Authentication and semantic validation still run after
 * decoding.
 */
bool validRequestWire(std::string_view bytes) noexcept
{
    unsigned seen = 0;
    std::size_t paths = 0;
    while (!bytes.empty())
    {
        std::uint64_t key = 0;
        if (!takeRequestVarint(bytes, key))
            return false;
        const auto field = key >> 3;
        const auto wire = key & 7;
        if (!field || field > 13)
            return false;
        const auto mask = 1U << field;
        if (field != 10 && (seen & mask))
            return false;
        seen |= mask;
        if (field == 1 || field == 3 || field == 8 || field == 12)
        {
            std::uint64_t value = 0;
            if (wire != 0 || !takeRequestVarint(bytes, value) ||
                (field == 8 && value > UINT32_MAX) ||
                (field == 12 && value > 1))
                return false;
            continue;
        }
        std::uint64_t length = 0;
        if (wire != 2 || !takeRequestVarint(bytes, length) ||
            length > bytes.size())
            return false;
        std::size_t limit = bytes.size();
        switch (field)
        {
        case 2:
        case 4:
            limit = 64;
            break;
        case 5:
            limit = 128;
            break;
        case 7:
            limit = 256;
            break;
        case 9:
        case 10:
        case 11:
            limit = 32;
            break;
        case 13:
            limit = 55;
            break;
        default:
            // Field6 is opaque: the existing frame limit bounds its
            // single allocation; do not parse its application
            // payload.
            break;
        }
        if (length > limit ||
            (field == 10 && ++paths > maxServiceHops))
            return false;
        bytes.remove_prefix(static_cast<std::size_t>(length));
    }
    return true;
}

/** @brief Scrubs owned payloads even when queued or duplicate
 * completions are discarded. */
struct OwnedResponse final
{
    explicit OwnedResponse(arena::rpc::Response response)
        : value(std::move(response))
    {
    }
    OwnedResponse(OwnedResponse&&) = default;
    OwnedResponse(const OwnedResponse&) = delete;
    ~OwnedResponse()
    {
        if (!value.payload().empty())
            eraseSecret(*value.mutable_payload());
    }
    /// The only protobuf payload owned by this move-only handoff.
    arena::rpc::Response value;
    /// Local metadata, moved with the bounded reply to its owner.
    std::optional<logging::PlayerHash> playerHash;
};
} // namespace

namespace detail
{
struct ServerPeer;
struct ServerJob;

/** @brief Retires the owner's strong reference at the first real
 * completion. */
struct CompletionGate
{
    explicit CompletionGate(std::size_t limit)
        : capacity(limit)
    {
    }
    ~CompletionGate()
    {
        releaseStorage();
    }
    char* data() noexcept
    {
        return large ? large.get() : small.data();
    }
    void releaseStorage() noexcept
    {
        volatile char* bytes = data();
        for (std::size_t index = 0; index != dirty; ++index)
            bytes[index] = 0;
        used = dirty = 0;
        large.reset();
    }
    std::atomic<bool> claimed{false};
    std::atomic<bool> wakeFailed{false};
    std::mutex mutex;
    std::shared_ptr<ServerState> owner;
    std::uint64_t id{0};
    /// Small replies allocate no frame backing; larger replies
    /// allocate exactly their bounded size.
    std::array<char, 512> small;
    std::unique_ptr<char[]> large;
    const std::size_t capacity;
    std::size_t used{0}, dirty{0};
    bool internalFallback{false}, consumed{false};
    /// Guarded by the existing completion mutex.
    std::optional<logging::PlayerHash> playerHash;
    void submit(Server::Reply);
};

struct ServerState : std::enable_shared_from_this<ServerState>
{
    ServerState(
        boost::asio::any_io_executor target,
        Server::Config value,
        Server::Handlers routes
    )
        : executor(boost::asio::make_strand(std::move(target)))
        , config(std::move(value))
        , handlers(std::move(routes))
        , listener(executor)
        , acceptTimer(executor)
        , stopTimer(executor)
        , completionTimer(executor)
    {
        if (!identity(config.service) ||
            !config.endpoint.address().is_loopback() ||
            config.callerTokens.empty() ||
            config.callerTokens.size() > 32 || config.maxPeers < 1 ||
            config.maxPeers > 4096 || config.maxActive < 1 ||
            config.maxActive > 4096 || config.maxFrame < 128 ||
            config.maxFrame > Client::maxFrame ||
            config.maxBudget < 1ms || config.maxBudget > 30s ||
            config.readTimeout < 1ms || config.readTimeout > 1s ||
            config.writeTimeout < 1ms || config.writeTimeout > 1s ||
            handlers.empty() || handlers.size() > 128)
            throw std::invalid_argument(
                "invalid bounded RPC server configuration"
            );
        for (const auto& [caller, token] : config.callerTokens)
            if (!identity(caller) || token.size() < 32 ||
                token.size() > 256)
                throw std::invalid_argument(
                    "invalid RPC peer credential"
                );
        for (const auto& [name, handler] : handlers)
            if (!method(name) || !handler)
                throw std::invalid_argument(
                    "invalid RPC handler registration"
                );
        if (config.diagnostics)
            traceSource = &logging::processTraceSource();
        listener.open(config.endpoint.protocol());
        listener.set_option(Tcp::acceptor::reuse_address(true));
        listener.bind(config.endpoint);
        listener.listen(128);
        boundPort = listener.local_endpoint().port();
    }

    ~ServerState()
    {
        for (auto& [caller, token] : config.callerTokens)
            eraseSecret(token);
    }

    void accept();
    void
    admit(const std::shared_ptr<ServerPeer>&, arena::rpc::Request);
    void complete(std::uint64_t, OwnedResponse);
    void beginStop(std::chrono::milliseconds);
    void forceStop();
    void drainCompletion(std::uint64_t);
    void pollCompletions();
    void checkStopped()
    {
        if (stopRequested.load() && !listener.is_open() &&
            peers.empty() && jobs.empty())
        {
            boost::system::error_code ignored;
            stopTimer.cancel(ignored);
            completionTimer.cancel(ignored);
            if (!pendingHandlers.load() && !physicalPeers.load() &&
                !physicalJobCount.load())
                stopped.store(true);
        }
    }
    /** @brief Counts the callback itself, including cancellation and
     * stop tails. */
    struct HandlerLoan
    {
        explicit HandlerLoan(std::shared_ptr<ServerState> value)
            : state(std::move(value))
        {
            ++state->pendingHandlers;
        }
        HandlerLoan(HandlerLoan&& other) noexcept
            : state(std::move(other.state))
        {
        }
        HandlerLoan(const HandlerLoan&) = delete;
        ~HandlerLoan()
        {
            if (state)
                --state->pendingHandlers;
        }
        void finish()
        {
            const auto owner = std::move(state);
            --owner->pendingHandlers;
            owner->checkStopped();
        }
        std::shared_ptr<ServerState> state;
    };
    template <class Action> auto tracked(Action action)
    {
        return [loan = HandlerLoan(shared_from_this()),
                action = std::move(action)](auto&&... args) mutable
        {
            try
            {
                action(std::forward<decltype(args)>(args)...);
            }
            catch (...)
            {
                loan.finish();
                throw;
            }
            loan.finish();
        };
    }

    Strand executor;
    Server::Config config;
    /// Initialized before listener admission; process-owned, not a
    /// request root.
    logging::TraceSource* traceSource{nullptr};
    const Server::Handlers handlers;
    Tcp::acceptor listener;
    boost::asio::steady_timer acceptTimer, stopTimer, completionTimer;
    bool completionPollArmed{false};
    std::uint16_t boundPort{0};
    std::uint64_t sequence{0}, jobSequence{0};
    std::map<std::uint64_t, std::shared_ptr<ServerPeer>> peers;
    std::map<std::uint64_t, std::shared_ptr<ServerJob>> jobs;
    std::atomic<std::size_t> peerCount{0}, activeCount{0},
        pendingHandlers{0}, physicalPeers{0}, physicalJobCount{0};
    std::atomic<std::uint64_t> accepted{0}, rejected{0}, completed{0},
        cancelled{0};
    std::atomic<bool> stopRequested{false}, stopped{false};
};

struct ServerPeer : std::enable_shared_from_this<ServerPeer>
{
    ServerPeer(
        const std::shared_ptr<ServerState>& state,
        std::uint64_t identity,
        Tcp::socket connection
    )
        : owner(state)
        , id(identity)
        , socket(std::move(connection))
        , timer(state->executor)
        , stateLifetime(state)
    {
        ++state->physicalPeers;
    }

    ~ServerPeer()
    {
        eraseSecret(input);
        eraseSecret(output);
        --stateLifetime->physicalPeers;
        stateLifetime->checkStopped();
    }

    enum class Phase
    {
        Reading,
        Executing,
        RetiringMonitor,
        Writing,
        RetiringWrite,
        Closed
    };

    void read()
    {
        const auto state = owner.lock();
        if (!state || state->stopRequested.load())
            return close();
        phase = Phase::Reading;
        const auto generation = cycle;
        armTimer(state->config.readTimeout, Phase::Reading);
        boost::asio::async_read(
            socket,
            boost::asio::buffer(header),
            state->tracked(
                [self = shared_from_this(),
                 generation](auto error, std::size_t)
                {
                    if (self->closed || self->cycle != generation ||
                        self->phase != Phase::Reading)
                        return;
                    const auto state = self->owner.lock();
                    if (error || !state ||
                        Clock::now() >= self->phaseDeadline)
                        return self->close();
                    std::uint32_t length = 0;
                    for (const auto byte : self->header)
                        length = (length << 8) | byte;
                    if (!length || length > state->config.maxFrame)
                    {
                        ++state->rejected;
                        return self->close();
                    }
                    self->input.resize(length);
                    boost::asio::async_read(
                        self->socket,
                        boost::asio::buffer(self->input),
                        state->tracked(
                            [self,
                             generation](auto error, std::size_t)
                            {
                                if (self->closed ||
                                    self->cycle != generation ||
                                    self->phase != Phase::Reading)
                                    return;
                                const auto state = self->owner.lock();
                                if (error || !state ||
                                    Clock::now() >=
                                        self->phaseDeadline)
                                    return self->close();
                                boost::system::error_code ignored;
                                self->timer.cancel(ignored);
                                if (state->config.strictRequestWire &&
                                    !validRequestWire(self->input))
                                {
                                    eraseSecret(self->input);
                                    std::string{}.swap(self->input);
                                    ++state->rejected;
                                    return self->close();
                                }
                                arena::rpc::Request request;
                                const bool
                                    parsed = request.ParseFromString(
                                        self->input
                                    );
                                eraseSecret(self->input);
                                std::string{}.swap(self->input);
                                if (!parsed)
                                {
                                    eraseSecret(
                                        *request
                                             .mutable_service_token()
                                    );
                                    eraseSecret(
                                        *request.mutable_payload()
                                    );
                                    ++state->rejected;
                                    return self->close();
                                }
                                self->phase = Phase::Executing;
                                state->admit(
                                    self,
                                    std::move(request)
                                );
                            }
                        )
                    );
                }
            )
        );
    }

    void monitor()
    {
        const auto state = owner.lock();
        if (!state)
            return close();
        monitorPending = true;
        socket.async_read_some(
            boost::asio::buffer(extra),
            state->tracked(
                [self = shared_from_this(),
                 generation = cycle,
                 job = jobId](auto error, std::size_t bytes)
                {
                    if (self->closed || self->cycle != generation ||
                        self->jobId != job)
                        return;
                    self->monitorPending = false;
                    // Even operation_aborted may accompany a consumed
                    // byte. Never discard it.
                    if (self->phase == Phase::RetiringMonitor &&
                        error ==
                            boost::asio::error::operation_aborted &&
                        bytes == 0)
                        self->resume();
                    else
                        self->close();
                }
            )
        );
    }

    void reply(OwnedResponse owned)
    {
        if (closed || replied)
            return;
        const auto state = owner.lock();
        if (!state)
            return close();
        replied = true;
        auto& response = owned.value;
        // Handler-provided acknowledgements never grant permission to
        // reuse a socket.
        response.set_keep_alive(false);
        const bool reusable = state->config.allowConnectionReuse &&
                              reuseRequested &&
                              !state->stopRequested.load() &&
                              response.status() == arena::rpc::OK &&
                              response.ByteSizeLong() <=
                                  state->config.maxFrame;
        if (reusable)
        {
            pendingResponse.emplace(std::move(owned));
            phase = Phase::RetiringMonitor;
            if (monitorPending)
            {
                boost::system::error_code ignored;
                socket.cancel(ignored);
            }
            resume();
            return;
        }
        writeReply(std::move(owned), false);
    }

    void armTimer(std::chrono::milliseconds timeout, Phase expected)
    {
        const auto state = owner.lock();
        phaseDeadline = Clock::now() + timeout;
        timer.expires_at(phaseDeadline);
        ++timerPending;
        try
        {
            timer.async_wait(state->tracked(
                [self = shared_from_this(),
                 generation = cycle,
                 expected](auto error)
                {
                    if (self->cycle != generation)
                        return;
                    --self->timerPending;
                    if (!error && self->phase == expected)
                        self->close();
                    self->resume();
                }
            ));
        }
        catch (...)
        {
            --timerPending;
            throw;
        }
    }

    void resume()
    try
    {
        if (closed)
            return;
        if (phase == Phase::RetiringMonitor && !monitorPending &&
            !timerPending && !jobTimerPending)
        {
            auto response = std::move(*pendingResponse);
            pendingResponse.reset();
            writeReply(std::move(response), true);
        }
        else if (phase == Phase::RetiringWrite && !timerPending)
        {
            correlationId.clear();
            trace.reset();
            requestId = jobId = 0;
            replyDeadline.reset();
            replied = reuseRequested = false;
            // Old response buffers and every cycle timer have retired
            // before admission reopens.
            responseJob.reset();
            ++cycle;
            read();
        }
    }
    catch (...)
    {
        close();
    }

    void writeReply(OwnedResponse owned, bool reusable)
    try
    {
        if (closed)
            return;
        const auto state = owner.lock();
        if (!state)
            return close();
        auto& response = owned.value;
        if (replyDeadline && Clock::now() >= *replyDeadline)
        {
            response.set_status(arena::rpc::DEADLINE_EXCEEDED);
            response.set_retryable(false);
        }
        response.set_request_id(requestId);
        response.set_correlation_id(correlationId);
        response.set_protocol_version(protocolVersion);
        response.set_keep_alive(
            reusable && !state->stopRequested.load() &&
            response.status() == arena::rpc::OK
        );
        if (!arena::rpc::Status_IsValid(response.status()) ||
            response.ByteSizeLong() > state->config.maxFrame)
        {
            response.set_status(arena::rpc::INTERNAL);
            response.set_retryable(false);
            response.set_keep_alive(false);
            eraseSecret(*response.mutable_payload());
        }
        if (response.status() != arena::rpc::OK)
            eraseSecret(*response.mutable_payload());
        if (trace)
            trace->finish(
                response.status(),
                response.retryable(),
                0,
                response.status() == arena::rpc::OK ? owned.playerHash
                                                    : std::nullopt
            );
        const bool next = response.keep_alive();
        const auto size = static_cast<std::uint32_t>(
            response.ByteSizeLong()
        );
        output.resize(4 + size);
        for (unsigned index = 0; index != 4; ++index)
            output[index] = static_cast<char>(
                size >> (24 - 8 * index)
            );
        if (!response.SerializeToArray(
                output.data() + 4,
                static_cast<int>(size)
            ))
            return close();
        eraseSecret(*response.mutable_payload());
        phase = Phase::Writing;
        const auto generation = cycle;
        armTimer(state->config.writeTimeout, Phase::Writing);
        boost::asio::async_write(
            socket,
            boost::asio::buffer(output),
            state->tracked(
                [self = shared_from_this(),
                 generation,
                 next](auto error, std::size_t bytes)
                {
                    if (self->closed || self->cycle != generation ||
                        self->phase != Phase::Writing)
                        return;
                    const auto state = self->owner.lock();
                    if (error ||
                        Clock::now() >= self->phaseDeadline ||
                        bytes != self->output.size() || !next ||
                        !state || state->stopRequested.load() ||
                        self->cycle ==
                            std::numeric_limits<std::uint64_t>::max())
                        return self->close();
                    boost::system::error_code ignored;
                    self->timer.cancel(ignored);
                    eraseSecret(self->output);
                    std::string{}.swap(self->output);
                    // Do not accumulate canceled write timers across
                    // persistent cycles.
                    self->phase = Phase::RetiringWrite;
                    self->resume();
                }
            )
        );
    }
    catch (...)
    {
        close();
    }

    void failure(arena::rpc::Status status)
    {
        arena::rpc::Response response;
        response.set_status(status);
        reply(OwnedResponse(std::move(response)));
    }

    void close();

    /// First member is destroyed last, after socket/timer/buffer
    /// retirement. Job -> Peer stays weak; close or the successful
    /// reuse boundary breaks the lease.
    std::shared_ptr<ServerJob> responseJob;
    std::weak_ptr<ServerState> owner;
    const std::uint64_t id;
    Tcp::socket socket;
    boost::asio::steady_timer timer;
    std::array<unsigned char, 4> header{};
    std::array<char, 1> extra{};
    std::string input, output, correlationId;
    std::uint64_t requestId{0}, jobId{0};
    bool closed{false}, replied{false}, reuseRequested{false},
        monitorPending{false}, jobTimerPending{false};
    std::size_t timerPending{0};
    std::uint64_t cycle{1};
    Phase phase{Phase::Reading};
    Clock::time_point phaseDeadline{};
    std::optional<Clock::time_point> replyDeadline;
    std::optional<OwnedResponse> pendingResponse;
    /// Keeps physical callback accounting alive after the listener
    /// owner is released.
    const std::shared_ptr<ServerState> stateLifetime;
    /// Decoded-request diagnostics; no arbitrary request bytes
    /// retained.
    std::optional<RpcTrace> trace;
};

struct ServerJob : std::enable_shared_from_this<ServerJob>
{
    struct PhysicalLoan
    {
        explicit PhysicalLoan(std::shared_ptr<ServerState> value)
            : state(std::move(value))
        {
            ++state->physicalJobCount;
        }
        ~PhysicalLoan()
        {
            --state->physicalJobCount;
            state->checkStopped();
        }
        std::shared_ptr<ServerState> state;
    };
    ServerJob(
        const std::shared_ptr<ServerState>& state,
        const std::shared_ptr<ServerPeer>& connection,
        std::shared_ptr<CompletionGate> completion
    )
        : physical(state)
        , owner(state)
        , peer(connection)
        , gate(std::move(completion))
        , deadline(state->executor)
    {
    }

    void requestCancel()
    {
        if (cancelNeeded || gate->claimed.load())
            return;
        cancelNeeded = true;
        if (const auto state = owner.lock())
            ++state->cancelled;
        invokeCancel();
    }
    void invokeCancel()
    {
        if (!returned || cancelSent || !cancelNeeded ||
            gate->claimed.load())
            return;
        cancelSent = true;
        // Invocation is once-only, but capture lifetime includes the
        // physical response tail.
        if (cancel)
            try
            {
                cancel();
            }
            catch (...)
            {
            }
    }

    /// Declared first so timer, gate and cancellation captures retire
    /// before the credit.
    PhysicalLoan physical;
    std::weak_ptr<ServerState> owner;
    std::weak_ptr<ServerPeer> peer;
    std::shared_ptr<CompletionGate> gate;
    boost::asio::steady_timer deadline;
    Server::Cancellation cancel;
    bool returned{false}, cancelNeeded{false}, cancelSent{false};
};

void ServerPeer::close()
{
    if (closed)
        return;
    closed = true;
    phase = Phase::Closed;
    pendingResponse.reset();
    if (trace)
        trace->finish(arena::rpc::CANCELLED);
    boost::system::error_code ignored;
    timer.cancel(ignored);
    socket.cancel(ignored);
    socket.close(ignored);
    if (const auto state = owner.lock())
    {
        if (const auto job = state->jobs.find(jobId);
            job != state->jobs.end())
            job->second->requestCancel();
        state->peers.erase(id);
        --state->peerCount;
        state->checkStopped();
    }
}

void CompletionGate::submit(Server::Reply result)
{
    OwnedResponse owned(std::move(result.response));
    std::shared_ptr<ServerState> state;
    {
        std::lock_guard lock(mutex);
        if (claimed.load())
            return;
        state = owner;
        if (!state)
            return;
        try
        {
            // The framework replaces only these fields before its
            // final frame bound.
            owned.value.clear_request_id();
            if (!owned.value.correlation_id().empty())
                eraseSecret(*owned.value.mutable_correlation_id());
            owned.value.clear_correlation_id();
            owned.value.clear_protocol_version();
            owned.value.clear_keep_alive();
            const auto size = owned.value.ByteSizeLong();
            internalFallback = !arena::rpc::Status_IsValid(
                                   owned.value.status()
                               ) ||
                               size > capacity;
            if (!internalFallback)
            {
                if (size > small.size())
                    large.reset(new char[size]);
                used = dirty = size;
                internalFallback = !owned.value.SerializeToArray(
                    data(),
                    static_cast<int>(used)
                );
            }
        }
        catch (...)
        {
            // An allocation-free outcome still records that the
            // actual business job ended.
            internalFallback = true;
        }
        if (!internalFallback &&
            owned.value.status() == arena::rpc::OK)
            playerHash = std::move(result.playerHash);
        claimed.store(true);
    }
    if (state)
        try
        {
            boost::asio::post(
                state->executor,
                state->tracked([state, id = id]
                               { state->drainCompletion(id); })
            );
        }
        catch (...)
        {
            // One retained result per admitted job; the prearmed
            // owner poll drains it.
            wakeFailed.store(true);
        }
}

void ServerState::drainCompletion(std::uint64_t id)
{
    const auto found = jobs.find(id);
    if (found == jobs.end())
        return;
    const auto gate = found->second->gate;
    OwnedResponse ready(arena::rpc::Response{});
    {
        std::lock_guard lock(gate->mutex);
        if (!gate->claimed.load() || gate->consumed)
            return;
        try
        {
            if (gate->internalFallback)
                ready.value.set_status(arena::rpc::INTERNAL);
            else if (!ready.value.ParseFromArray(
                         gate->data(),
                         static_cast<int>(gate->used)
                     ))
            {
                eraseSecret(*ready.value.mutable_payload());
                ready.value.Clear();
                ready.value.set_status(arena::rpc::INTERNAL);
            }
        }
        catch (...)
        {
            // Keep the bounded bytes and owner until allocation
            // permits consumption.
            gate->wakeFailed.store(true);
            return;
        }
        if (ready.value.status() == arena::rpc::OK)
            ready.playerHash = std::move(gate->playerHash);
        gate->playerHash.reset();
        gate->releaseStorage();
        gate->consumed = true;
        gate->owner.reset();
    }
    complete(id, std::move(ready));
}

void ServerState::pollCompletions()
{
    if (completionPollArmed || jobs.empty())
        return;
    completionTimer.expires_after(10ms);
    completionPollArmed = true;
    try
    {
        completionTimer.async_wait(tracked(
            [self = shared_from_this()](auto error)
            {
                self->completionPollArmed = false;
                if (!error)
                {
                    for (auto it = self->jobs.begin();
                         it != self->jobs.end();)
                    {
                        const auto current = it++;
                        if (current->second->gate->wakeFailed.load())
                            self->drainCompletion(current->first);
                    }
                    self->pollCompletions();
                }
            }
        ));
    }
    catch (...)
    {
        completionPollArmed = false;
        throw;
    }
}

void ServerState::accept()
{
    if (stopRequested.load())
        return;
    listener.async_accept(tracked(
        [self = shared_from_this()](auto error, Tcp::socket socket)
        {
            if (!error)
            {
                // Linux doubles this SO_SNDBUF request; it remains a
                // fixed per-peer kernel bound, separate from the
                // protobuf frame.
                boost::system::error_code optionError;
                socket.set_option(
                    boost::asio::socket_base::send_buffer_size(
                        16 * 1024
                    ),
                    optionError
                );
                if (self->stopRequested.load() || optionError ||
                    self->physicalPeers.load() >=
                        self->config.maxPeers ||
                    self->sequence ==
                        std::numeric_limits<std::uint64_t>::max())
                {
                    ++self->rejected;
                    boost::system::error_code ignored;
                    socket.close(ignored);
                }
                else
                {
                    const auto id = ++self->sequence;
                    auto peer = std::make_shared<ServerPeer>(
                        self,
                        id,
                        std::move(socket)
                    );
                    self->peers.emplace(id, peer);
                    ++self->peerCount;
                    peer->read();
                }
            }
            if (self->stopRequested.load())
                return;
            if (!error)
                self->accept();
            else
            {
                self->acceptTimer.expires_after(10ms);
                self->acceptTimer.async_wait(self->tracked(
                    [self](auto waitError)
                    {
                        if (!waitError)
                            self->accept();
                    }
                ));
            }
        }
    ));
}

void ServerState::admit(
    const std::shared_ptr<ServerPeer>& peer,
    arena::rpc::Request request
)
{
    peer->trace.emplace(
        config.diagnostics,
        traceSource,
        request.correlation_id(),
        true,
        config.metrics,
        RpcTrace::Side::Server
    );
    peer->trace->start(request.request_id());
    peer->requestId = request.request_id();
    peer->reuseRequested = request.keep_alive();
    peer->correlationId = correlation(request.correlation_id())
                              ? request.correlation_id()
                              : std::string{};
    const auto reject = [&](arena::rpc::Status status)
    {
        ++rejected;
        eraseSecret(*request.mutable_service_token());
        eraseSecret(*request.mutable_payload());
        peer->failure(status);
    };
    const auto traceParent = request.traceparent().empty()
                                 ? std::optional<tracing::TraceParent>{}
                                 : tracing::parseTraceParent(request.traceparent());
    if (!request.request_id() ||
        (!request.traceparent().empty() && !traceParent) ||
        !correlation(request.correlation_id()) ||
        !method(request.method()) ||
        request.idempotency_key().size() > 128 ||
        request.service_token().size() > 256 ||
        !std::all_of(
            request.idempotency_key().begin(),
            request.idempotency_key().end(),
            [](unsigned char c) { return c >= 32 && c <= 126; }
        ))
        return reject(arena::rpc::INVALID_ARGUMENT);
    if (request.protocol_version() != protocolVersion)
        return reject(arena::rpc::INCOMPATIBLE_VERSION);
    if (request.target_service() != config.service ||
        !identity(request.caller_service()))
        return reject(arena::rpc::INVALID_ARGUMENT);
    const auto credential = config.callerTokens.find(
        request.caller_service()
    );
    if (credential == config.callerTokens.end() ||
        !secretEqual(request.service_token(), credential->second))
        return reject(arena::rpc::UNAUTHENTICATED);
    eraseSecret(*request.mutable_service_token());
    if (request.service_path_size() < 1)
        return reject(arena::rpc::INVALID_ARGUMENT);
    if (request.service_path_size() >=
        static_cast<int>(maxServiceHops))
        return reject(arena::rpc::CALL_CYCLE);
    std::set<std::string> visited;
    for (const auto& node : request.service_path())
    {
        if (!identity(node))
            return reject(arena::rpc::INVALID_ARGUMENT);
        if (node == config.service || !visited.insert(node).second)
            return reject(arena::rpc::CALL_CYCLE);
    }
    if (request.service_path(request.service_path_size() - 1) !=
        request.caller_service())
        return reject(arena::rpc::INVALID_ARGUMENT);
    const auto handler = handlers.find(request.method());
    if (handler == handlers.end())
        return reject(arena::rpc::NOT_FOUND);
    if (stopRequested.load())
        return reject(arena::rpc::UNAVAILABLE);
    if (physicalJobCount.load() >= config.maxActive)
        return reject(arena::rpc::OVERLOADED);
    if (jobSequence == std::numeric_limits<std::uint64_t>::max())
        return reject(arena::rpc::INTERNAL);
    if (config.admission)
        try
        {
            if (!config.admission(request))
                return reject(arena::rpc::UNAVAILABLE);
        }
        catch (...)
        {
            return reject(arena::rpc::UNAVAILABLE);
        }
    const auto
        now = std::chrono::duration_cast<std::chrono::milliseconds>(
                  std::chrono::system_clock::now().time_since_epoch()
        )
                  .count();
    if (now < 0 ||
        request.deadline_unix_ms() <= static_cast<std::uint64_t>(now))
        return reject(arena::rpc::DEADLINE_EXCEEDED);
    const auto remaining = std::min<std::uint64_t>(
        request.deadline_unix_ms() - now,
        config.maxBudget.count()
    );
    Context context{
        Clock::now() + std::chrono::milliseconds(remaining),
        request.correlation_id(),
        {},
        traceParent};
    for (const auto& node : request.service_path())
        context.servicePath.push_back(node);
    context.servicePath.push_back(config.service);
    auto gate = std::make_shared<CompletionGate>(config.maxFrame);
    gate->owner = shared_from_this();
    gate->id = ++jobSequence;
    auto job = std::make_shared<ServerJob>(
        shared_from_this(),
        peer,
        gate
    );
    jobs.emplace(gate->id, job);
    peer->jobId = gate->id;
    peer->replyDeadline = context.deadline;
    try
    {
        // Arm the bounded fallback before external work can own a
        // completion.
        pollCompletions();
        job->deadline.expires_at(context.deadline);
        peer->jobTimerPending = true;
        job->deadline.async_wait(tracked(
            [job, generation = peer->cycle, id = gate->id](auto error)
            {
                const auto peer = job->peer.lock();
                if (!peer || peer->cycle != generation ||
                    peer->jobId != id)
                    return;
                if (!error && !job->gate->claimed.load())
                {
                    job->requestCancel();
                    peer->failure(arena::rpc::DEADLINE_EXCEEDED);
                }
                peer->jobTimerPending = false;
                peer->resume();
            }
        ));
        peer->monitor();
    }
    catch (...)
    {
        // No handler has run: revoke the provisional job without a
        // phantom loan.
        jobs.erase(gate->id);
        gate->owner.reset();
        gate->claimed.store(true);
        peer->jobId = 0;
        peer->jobTimerPending = false;
        boost::system::error_code ignored;
        job->deadline.cancel(ignored);
        eraseSecret(*request.mutable_payload());
        return peer->close();
    }
    ++activeCount;
    ++accepted;
    try
    {
        job->cancel = handler->second(
            std::move(request),
            std::move(context),
            [gate](auto response)
            { gate->submit(std::move(response)); }
        );
    }
    catch (...)
    {
        arena::rpc::Response response;
        response.set_status(arena::rpc::INTERNAL);
        gate->submit(std::move(response));
    }
    job->returned = true;
    job->invokeCancel();
}

void ServerState::complete(std::uint64_t id, OwnedResponse owned)
{
    auto& response = owned.value;
    const auto found = jobs.find(id);
    if (found == jobs.end())
        return;
    auto job = std::move(found->second);
    jobs.erase(found);
    boost::system::error_code ignored;
    job->deadline.cancel(ignored);
    --activeCount;
    ++completed;
    if (const auto peer = job->peer.lock(); peer && peer->jobId == id)
    {
        // A real completion ends business work, not an outstanding
        // socket write. Closed peers may still own canceled callbacks
        // and must retain the same loan.
        peer->responseJob = job;
        if (Clock::now() >= job->deadline.expiry())
        {
            response.set_status(arena::rpc::DEADLINE_EXCEEDED);
            response.set_retryable(false);
        }
        peer->reply(std::move(owned));
    }
    checkStopped();
}

void ServerState::beginStop(std::chrono::milliseconds grace)
{
    boost::system::error_code ignored;
    listener.cancel(ignored);
    listener.close(ignored);
    acceptTimer.cancel(ignored);
    std::vector<std::shared_ptr<ServerPeer>> idle;
    for (const auto& [id, peer] : peers)
        if (peer->phase == ServerPeer::Phase::Reading ||
            peer->phase == ServerPeer::Phase::RetiringWrite)
            idle.push_back(peer);
    for (auto& peer : idle)
        peer->close();
    if (grace == 0ms)
        forceStop();
    else
    {
        stopTimer.expires_after(grace);
        stopTimer.async_wait(tracked(
            [self = shared_from_this()](auto error)
            {
                if (!error)
                    self->forceStop();
            }
        ));
    }
    checkStopped();
}

void ServerState::forceStop()
{
    for (const auto& [id, job] : jobs)
        job->requestCancel();
    std::vector<std::shared_ptr<ServerPeer>> closing;
    for (const auto& [id, peer] : peers)
        closing.push_back(peer);
    for (auto& peer : closing)
        peer->close();
    checkStopped();
}
} // namespace detail

Server::Server(
    boost::asio::any_io_executor executor,
    Config config,
    Handlers handlers
)
    : m_state(std::make_shared<detail::ServerState>(
          std::move(executor), std::move(config), std::move(handlers)
      ))
{
    boost::asio::post(
        m_state->executor,
        m_state->tracked([state = m_state] { state->accept(); })
    );
}
Server::~Server() noexcept
{
    try
    {
        stop();
    }
    catch (...)
    {
    }
}
std::uint16_t Server::port() const noexcept
{
    return m_state->boundPort;
}
Server::Stats Server::stats() const noexcept
{
    const auto& state = *m_state;
    return Stats{
        state.peerCount.load(),
        state.activeCount.load(),
        state.accepted.load(),
        state.rejected.load(),
        state.completed.load(),
        state.cancelled.load(),
        state.stopRequested.load(),
        state.stopped.load(),
        state.pendingHandlers.load(),
        state.physicalPeers.load(),
        state.physicalJobCount.load()};
}
void Server::stop(std::chrono::milliseconds grace)
{
    if (grace < 0ms || grace > 10s)
        throw std::invalid_argument("invalid RPC shutdown grace");
    if (m_state->stopRequested.exchange(true))
        return;
    boost::asio::post(
        m_state->executor,
        m_state->tracked([state = m_state, grace]
                         { state->beginStop(grace); })
    );
}
} // namespace arena::internal_rpc

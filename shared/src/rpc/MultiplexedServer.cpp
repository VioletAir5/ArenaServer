/** @file
 * @brief Owns independent multiplex handler deadlines and physical
 * completion loans on one strand.
 */
#include "rpc/MultiplexedServer.h"
#include "runtime/TimerCancellation.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <limits>
#include <map>
#include <mutex>
#include <optional>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <boost/asio/post.hpp>
#include <boost/asio/steady_timer.hpp>

#include "Diagnostics.h"
#include "RequestContract.h"
#include "security/SecureErase.h"

namespace arena::internal_rpc
{
namespace
{
using Clock = std::chrono::steady_clock;
using Owner = MultiplexedChannel::Owner;
using Tcp = boost::asio::ip::tcp;
using Status = arena::rpc::Status;
using arena::security::eraseSecret;
using namespace std::chrono_literals;

void increment(std::atomic<std::uint64_t>& value) noexcept
{
    auto current = value.load(std::memory_order_relaxed);
    while (current != UINT64_MAX && !value.compare_exchange_weak(
                                        current,
                                        current + 1,
                                        std::memory_order_relaxed
                                    ))
    {
    }
}
struct Counters
{
    std::atomic<std::size_t> active{0}, callbacks{0},
        reservedResults{0};
    std::atomic<std::uint64_t> accepted{0}, completed{0},
        cancelled{0}, admissionNotices{0};
    std::atomic<bool> drainReady{false};
};
/** @brief Releases handler credit only after every borrowed token
 * dies. */
struct PhysicalLoan
{
    explicit PhysicalLoan(std::shared_ptr<Counters> value)
        : counters(std::move(value))
    {
        ++counters->active;
    }
    ~PhysicalLoan()
    {
        if (resultReserved)
            --counters->reservedResults;
        --counters->active;
    }

    bool reserveResult(std::size_t limit) noexcept
    {
        if (resultReserved)
            return true;
        auto used = counters->reservedResults.load();
        while (used < limit)
        {
            if (counters->reservedResults
                    .compare_exchange_weak(used, used + 1))
            {
                resultReserved = true;
                return true;
            }
        }
        return false;
    }

    const std::shared_ptr<Counters> counters;
    // Access is under the completion gate mutex until the loan
    // retires.
    bool resultReserved{false};
};
/** @brief Counts a posted handler through destruction of its
 * captures. */
struct CallbackLoan
{
    explicit CallbackLoan(std::shared_ptr<Counters> value)
        : counters(std::move(value))
    {
        ++counters->callbacks;
    }
    CallbackLoan(CallbackLoan&& other) noexcept
        : counters(std::move(other.counters))
    {
    }
    CallbackLoan(const CallbackLoan&) = delete;
    ~CallbackLoan()
    {
        if (counters)
            --counters->callbacks;
    }
    std::shared_ptr<Counters> counters;
};
template <class Action> struct Tracked
{
    // Destroy the action and all of its captures before its callback
    // loan.
    CallbackLoan loan;
    Action action;
    template <class... Args> void operator()(Args&&... args)
    {
        action(std::forward<Args>(args)...);
    }
};
struct RequestCleanup
{
    arena::rpc::Request& value;
    ~RequestCleanup()
    {
        eraseSecret(*value.mutable_service_token());
        eraseSecret(*value.mutable_payload());
    }
};
struct ResponseCleanup
{
    arena::rpc::Response& value;
    ~ResponseCleanup()
    {
        eraseSecret(*value.mutable_payload());
    }
};
} // namespace

struct MultiplexedServer::State : std::enable_shared_from_this<State>
{
    /** @brief Claims one actual completion without unbounded owner
     * posts. */
    struct Gate final : ResultAdmission
    {
        // Credit survives storage, callback copies and the weak wake
        // owner.
        const std::shared_ptr<PhysicalLoan> physical;
        std::weak_ptr<State> owner;
        const std::uint64_t callId;
        const std::size_t capacity;
        const std::size_t resultLimit;
        std::atomic<bool> claimed{false}, ready{false},
            admitted{false};
        std::mutex mutex;
        std::array<char, 512> small{};
        std::unique_ptr<char[]> large;
        std::size_t used{0};
        bool fallback{false};
        /// Verified local diagnostic metadata guarded with the reply.
        std::optional<logging::PlayerHash> playerHash;

        Gate(
            std::shared_ptr<PhysicalLoan> loan,
            std::weak_ptr<State> state,
            std::uint64_t id,
            std::size_t maximum,
            std::size_t maxResults
        )
            : physical(std::move(loan))
            , owner(std::move(state))
            , callId(id)
            , capacity(maximum)
            , resultLimit(maxResults)
        {
        }
        ~Gate() override
        {
            release();
        }
        bool reserve() noexcept override
        {
            std::lock_guard lock(mutex);
            return !claimed.load() &&
                   physical->reserveResult(resultLimit);
        }

        void accepted() noexcept override
        {
            {
                std::lock_guard lock(mutex);
                if (!physical->resultReserved ||
                    admitted.exchange(true))
                    return;
            }
            if (const auto state = owner.lock())
                state->wake(callId);
        }

        char* data() noexcept
        {
            return large ? large.get() : small.data();
        }
        void release() noexcept
        {
            eraseSecret(std::span(data(), used));
            used = 0;
            large.reset();
        }
        void submit(Server::Reply result) noexcept
        {
            auto& response = result.response;
            ResponseCleanup cleanup{response};
            bool expected = false;
            if (!claimed.compare_exchange_strong(expected, true))
                return;
            {
                std::lock_guard lock(mutex);
                try
                {
                    // Transport metadata always comes from the
                    // admitted entry.
                    response.clear_request_id();
                    response.clear_correlation_id();
                    response.clear_protocol_version();
                    response.clear_keep_alive();
                    const auto size = response.ByteSizeLong();
                    fallback = !arena::rpc::Status_IsValid(
                                   response.status()
                               ) ||
                               size > capacity;
                    if (!fallback)
                    {
                        if (size > small.size())
                            large = std::make_unique<char[]>(size);
                        used = size;
                        fallback = !response.SerializeToArray(
                            data(),
                            static_cast<int>(used)
                        );
                    }
                }
                catch (...)
                {
                    fallback = true;
                }
                if (!fallback && response.status() == arena::rpc::OK)
                    playerHash = std::move(result.playerHash);
                ready.store(true, std::memory_order_release);
            }
            if (const auto state = owner.lock())
                state->wake(callId);
        }
    };
    struct Job
    {
        // A deadline callback retains the entire job through its own
        // return.
        const std::shared_ptr<PhysicalLoan> physical;
        const std::shared_ptr<Gate> gate;
        const std::uint64_t id;
        const std::string correlationId;
        boost::asio::steady_timer deadline;
        Server::Cancellation cancel;
        detail::RpcTrace trace;
        bool returned{false}, cancelNeeded{false}, cancelSent{false},
            responded{false}, admissionSent{false};

        Job(std::shared_ptr<PhysicalLoan> loan,
            std::shared_ptr<Gate> completion,
            Owner owner,
            std::uint64_t callId,
            std::string correlation,
            detail::RpcTrace diagnostic)
            : physical(std::move(loan))
            , gate(std::move(completion))
            , id(callId)
            , correlationId(std::move(correlation))
            , deadline(owner)
            , trace(std::move(diagnostic))
        {
        }
    };

    State(
        Owner executor,
        Server::Config options,
        Server::Handlers routes,
        MultiplexedChannel::Limits caps,
        std::size_t maxResults
    )
        : owner(std::move(executor))
        , config(std::move(options))
        , handlers(std::move(routes))
        , limits(caps)
        , maxAwaitingResults(maxResults)
        , counters(std::make_shared<Counters>())
        , poll(owner)
    {
        if (!detail::validServiceIdentity(config.service) ||
            !config.endpoint.address().is_loopback() ||
            config.callerTokens.empty() ||
            config.callerTokens.size() > 32 || config.maxPeers < 1 ||
            config.maxPeers > 4096 || config.maxActive < 1 ||
            config.maxActive > 4096 ||
            maxAwaitingResults >= config.maxActive ||
            config.maxFrame < 128 ||
            config.maxFrame > Client::maxFrame ||
            config.maxBudget < 1ms || config.maxBudget > 30s ||
            config.readTimeout < 1ms || config.readTimeout > 1s ||
            config.writeTimeout < 1ms || config.writeTimeout > 1s ||
            handlers.empty() || handlers.size() > 128)
            throw std::invalid_argument(
                "invalid multiplex RPC server configuration"
            );
        for (const auto& [caller, token] : config.callerTokens)
            if (!detail::validServiceIdentity(caller) ||
                token.size() < 32 || token.size() > 256)
                throw std::invalid_argument(
                    "invalid RPC peer credential"
                );
        for (const auto& [name, handler] : handlers)
            if (!detail::validMethod(name) || !handler)
                throw std::invalid_argument(
                    "invalid RPC handler registration"
                );
        notifiedJobs.reserve(config.maxActive);
        drainingNotifications.reserve(config.maxActive);
        limits.admissionNotices = maxAwaitingResults != 0;
        limits.maxPayloadBytes = std::min(
            limits.maxPayloadBytes,
            config.maxFrame
        );
        if (limits.maxPayloadBytes < 128)
            throw std::invalid_argument(
                "multiplex RPC metadata frame is too small"
            );
        if (config.diagnostics)
            traceSource = &logging::processTraceSource();
    }
    ~State()
    {
        for (auto& [caller, token] : config.callerTokens)
            eraseSecret(token);
    }
    template <class Action> auto tracked(Action action)
    {
        return Tracked<Action>{
            CallbackLoan(counters),
            std::move(action)};
    }
    void attach(Tcp::socket socket)
    {
        const auto weak = weak_from_this();
        channel = std::make_unique<MultiplexedChannel>(
            owner,
            std::move(socket),
            MultiplexSide::Server,
            limits,
            [weak](MultiplexFrame frame)
            {
                if (const auto self = weak.lock())
                    self->receive(std::move(frame));
            },
            [weak](auto)
            {
                if (const auto self = weak.lock())
                {
                    self->stopping.store(true);
                    self->pump();
                }
            }
        );
    }
    void postWakeLocked()
    {
        if (wakePending || counters->drainReady.load())
            return;
        boost::asio::post(
            owner,
            tracked(
                [self = shared_from_this()]
                {
                    {
                        std::lock_guard lock(self->ingress);
                        self->wakePending = false;
                    }
                    self->pump();
                }
            )
        );
        wakePending = true;
    }
    void start()
    {
        std::lock_guard lock(ingress);
        if (started || stopping.load())
            return;
        postWakeLocked();
        started = true;
    }
    void wake(std::uint64_t callId = 0) noexcept
    {
        try
        {
            std::lock_guard lock(ingress);
            if (!started || counters->drainReady.load())
                return;
            if (callId && !scanNotifications)
            {
                if (notifiedJobs.size() < config.maxActive)
                    notifiedJobs.push_back(callId);
                else
                    scanNotifications = true;
            }
            postWakeLocked();
        }
        catch (...)
        {
            // A prearmed periodic owner poll consumes the same
            // bounded gates.
        }
    }
    void stop() noexcept
    {
        bool running;
        {
            std::lock_guard lock(ingress);
            stopping.store(true);
            running = started;
        }
        channel->stop();
        if (running)
            wake();
        else
            counters->drainReady.store(true);
    }
    Stats stats() const noexcept
    {
        return {
            counters->active.load(),
            counters->accepted.load(),
            counters->completed.load(),
            counters->cancelled.load(),
            counters->drainReady.load() &&
                !counters->callbacks.load() &&
                channel->stats().stopped,
            counters->reservedResults.load(),
            counters->admissionNotices.load()};
    }
    void stopTransport() noexcept
    {
        stopping.store(true);
        channel->stop();
    }
    bool sendResponse(
        std::uint64_t id,
        std::string_view correlationId,
        arena::rpc::Response response,
        std::shared_ptr<const void> physical = {},
        detail::RpcTrace* trace = nullptr,
        std::optional<logging::PlayerHash> playerHash = {}
    ) noexcept
    {
        ResponseCleanup cleanup{response};
        try
        {
            response.set_request_id(id);
            response.set_correlation_id(
                correlationId.data(),
                correlationId.size()
            );
            response.set_protocol_version(protocolVersion);
            response.set_keep_alive(false);
            if (!arena::rpc::Status_IsValid(response.status()) ||
                response.ByteSizeLong() > limits.maxPayloadBytes)
            {
                eraseSecret(*response.mutable_payload());
                response.Clear();
                response.set_request_id(id);
                response.set_correlation_id(
                    correlationId.data(),
                    correlationId.size()
                );
                response.set_protocol_version(protocolVersion);
                response.set_status(arena::rpc::INTERNAL);
            }
            if (response.status() == arena::rpc::OK ||
                response.status() == arena::rpc::OUTCOME_UNKNOWN ||
                response.status() ==
                    arena::rpc::INCOMPATIBLE_VERSION ||
                response.status() == arena::rpc::CALL_CYCLE)
                response.set_retryable(false);
            if (trace)
                trace->finish(
                    response.status(),
                    response.retryable(),
                    0,
                    response.status() == arena::rpc::OK ? playerHash
                                                        : std::nullopt
                );
            std::string bytes;
            struct Cleanup
            {
                std::string& value;
                ~Cleanup()
                {
                    eraseSecret(value);
                }
            } owned{bytes};
            if (response.ByteSizeLong() > limits.maxPayloadBytes ||
                !response.SerializeToString(&bytes) ||
                !channel->trySend(
                    MultiplexFrameKind::Response,
                    id,
                    bytes,
                    std::move(physical)
                ))
            {
                stopTransport();
                return false;
            }
            return true;
        }
        catch (...)
        {
            stopTransport();
            return false;
        }
    }
    void reject(
        std::uint64_t id,
        std::string_view correlationId,
        Status status
    )
    {
        arena::rpc::Response response;
        response.set_status(status);
        sendResponse(id, correlationId, std::move(response));
    }
    void receive(MultiplexFrame frame) noexcept
    {
        struct Cleanup
        {
            std::string& value;
            ~Cleanup()
            {
                eraseSecret(value);
            }
        } owned{frame.payload};
        try
        {
            if (frame.kind == MultiplexFrameKind::Cancel)
            {
                if (const auto found = jobs.find(frame.callId);
                    found != jobs.end())
                    cancel(
                        found->second,
                        arena::rpc::CANCELLED,
                        true
                    );
            }
            else if (frame.kind == MultiplexFrameKind::Request)
                admit(frame);
            else
                stopTransport();
        }
        catch (...)
        {
            stopTransport();
            wake();
        }
    }
    void admit(const MultiplexFrame& frame)
    {
        if (frame.callId <= lastRequestId ||
            (config.strictRequestWire &&
             !detail::validRequestWire(frame.payload)))
        {
            stopTransport();
            return;
        }
        lastRequestId = frame.callId;
        arena::rpc::Request request;
        RequestCleanup cleanup{request};
        if (!request.ParseFromString(frame.payload) ||
            request.request_id() != frame.callId ||
            request.keep_alive())
        {
            stopTransport();
            return;
        }
        const auto correlationId = detail::validCorrelation(
                                       request.correlation_id()
                                   )
                                       ? request.correlation_id()
                                       : std::string{};
        detail::RpcTrace trace(
            config.diagnostics,
            traceSource,
            correlationId,
            true,
            config.metrics,
            detail::RpcTrace::Side::Server
        );
        trace.start(frame.callId);
        const auto fail = [&](Status status)
        {
            trace.finish(status);
            reject(frame.callId, correlationId, status);
        };
        if (const auto error = detail::validateServerRequestIdentity(
                request,
                config
            ))
            return fail(*error);
        const auto handler = handlers.find(request.method());
        if (handler == handlers.end())
            return fail(arena::rpc::NOT_FOUND);
        if (stopping.load())
            return fail(arena::rpc::UNAVAILABLE);
        if (counters->active.load() >= config.maxActive)
            return fail(arena::rpc::OVERLOADED);
        if (config.admission)
            try
            {
                if (!config.admission(request))
                    return fail(arena::rpc::UNAVAILABLE);
            }
            catch (...)
            {
                return fail(arena::rpc::UNAVAILABLE);
            }
        auto context = detail::serverRequestContext(request, config);
        if (!context)
            return fail(context.error());
        trace.startServerSpan(
            config.tracer.get(),
            request.method(),
            context->traceParent
        );
        if (stopping.load())
            return fail(arena::rpc::UNAVAILABLE);
        std::shared_ptr<Job> job;
        try
        {
            auto physical = std::make_shared<PhysicalLoan>(counters);
            auto gate = std::make_shared<Gate>(
                physical,
                weak_from_this(),
                frame.callId,
                limits.maxPayloadBytes,
                maxAwaitingResults
            );
            job = std::make_shared<Job>(
                physical,
                gate,
                owner,
                frame.callId,
                correlationId,
                std::move(trace)
            );
            job->deadline.expires_at(context->deadline);
            jobs.emplace(frame.callId, job);
            // Polling already exists before any external Completion
            // can escape.
            job->deadline.async_wait(tracked(
                [self = shared_from_this(), job](auto error)
                {
                    // A completed job's cancelled timer does not
                    // perform additional owner-side draining.
                    if (!error)
                        self->cancel(
                            job,
                            arena::rpc::DEADLINE_EXCEEDED,
                            true
                        );
                }
            ));
        }
        catch (...)
        {
            if (job)
                job->trace.finish(arena::rpc::OVERLOADED);
            jobs.erase(frame.callId);
            return fail(arena::rpc::OVERLOADED);
        }
        increment(counters->accepted);
        try
        {
            if (maxAwaitingResults)
                context->resultAdmission = job->gate;
            job->cancel = handler->second(
                std::move(request),
                std::move(*context),
                [gate = job->gate](Server::Reply response)
                { gate->submit(std::move(response)); }
            );
        }
        catch (...)
        {
            arena::rpc::Response response;
            response.set_status(arena::rpc::INTERNAL);
            job->gate->submit(std::move(response));
        }
        job->returned = true;
        invokeCancel(job);
    }
    void invokeCancel(const std::shared_ptr<Job>& job) noexcept
    {
        if (!job->returned || !job->cancelNeeded || job->cancelSent ||
            job->gate->claimed.load())
            return;
        job->cancelSent = true;
        if (job->cancel)
            try
            {
                job->cancel();
            }
            catch (...)
            {
            }
    }
    void cancel(
        const std::shared_ptr<Job>& job, Status status, bool respond
    )
    {
        if (!respond && stopping.load())
            job->trace.finish(status);
        if (!job->responded && respond && !stopping.load())
        {
            job->responded = true;
            arena::rpc::Response response;
            response.set_status(status);
            sendResponse(
                job->id,
                job->correlationId,
                std::move(response),
                job->physical,
                &job->trace
            );
        }
        if (!job->cancelNeeded && !job->gate->claimed.load())
        {
            job->cancelNeeded = true;
            increment(counters->cancelled);
        }
        invokeCancel(job);
    }
    void publishAdmission(const std::shared_ptr<Job>& job)
    {
        if (job->admissionSent || job->responded || stopping.load() ||
            !job->gate->admitted.load())
            return;
        if (!channel->trySend(
                MultiplexFrameKind::Admission,
                job->id,
                {},
                job->physical
            ))
        {
            stopTransport();
            return;
        }
        job->admissionSent = true;
        increment(counters->admissionNotices);
    }

    bool drain(const std::shared_ptr<Job>& job)
    {
        const bool ready = job->gate->ready.load(
            std::memory_order_acquire
        );
        // Even when the final result is already ready, queue the
        // admission notice before its terminal response on the
        // strand.
        if (maxAwaitingResults)
            publishAdmission(job);
        if (!ready)
            return false;
        arena::rpc::Response response;
        ResponseCleanup cleanup{response};
        std::optional<logging::PlayerHash> playerHash;
        {
            std::lock_guard lock(job->gate->mutex);
            if (job->gate->fallback ||
                !response.ParseFromArray(
                    job->gate->data(),
                    static_cast<int>(job->gate->used)
                ))
            {
                eraseSecret(*response.mutable_payload());
                response.Clear();
                response.set_status(arena::rpc::INTERNAL);
            }
            playerHash = std::exchange(job->gate->playerHash, {});
            job->gate->release();
        }
        boost::system::error_code ignored;
        arena::runtime::cancelTimer(job->deadline, ignored);
        increment(counters->completed);
        if (!job->responded && !stopping.load())
        {
            job->responded = true;
            if (Clock::now() >= job->deadline.expiry())
            {
                eraseSecret(*response.mutable_payload());
                response.Clear();
                response.set_status(arena::rpc::DEADLINE_EXCEEDED);
                response.set_retryable(false);
            }
            sendResponse(
                job->id,
                job->correlationId,
                std::move(response),
                job->physical,
                &job->trace,
                std::move(playerHash)
            );
        }
        return true;
    }
    void drainNotifications(bool periodic)
    {
        drainingNotifications.clear();
        {
            std::lock_guard lock(ingress);
            periodic = std::exchange(scanNotifications, false) ||
                       periodic;
            drainingNotifications.swap(notifiedJobs);
        }
        if (periodic || stopping.load())
        {
            for (auto it = jobs.begin(); it != jobs.end();)
            {
                const auto job = it->second;
                if (stopping.load())
                    cancel(job, arena::rpc::CANCELLED, false);
                if (drain(job))
                    it = jobs.erase(it);
                else
                    ++it;
            }
        }
        else
        {
            for (const auto id : drainingNotifications)
            {
                const auto entry = jobs.find(id);
                if (entry != jobs.end() && drain(entry->second))
                    jobs.erase(entry);
            }
        }
    }
    void pump(bool periodic = false) noexcept
    {
        if (pumping || counters->drainReady.load())
            return;
        pumping = true;
        struct Exit
        {
            bool& value;
            ~Exit()
            {
                value = false;
            }
        } guard{pumping};
        try
        {
            if (!channelStarted && !stopping.load())
            {
                channel->start();
                channelStarted = true;
            }
            if (stopping.load() && jobs.empty() &&
                !counters->active.load() && channel->stats().stopped)
            {
                counters->drainReady.store(true);
                return;
            }
            // The poll is armed before admitting externally owned
            // handler work.
            if (!pollPending)
            {
                poll.expires_after(5ms);
                poll.async_wait(tracked(
                    [self = shared_from_this()](auto)
                    {
                        self->pollPending = false;
                        self->pump(true);
                    }
                ));
                pollPending = true;
            }
            drainNotifications(periodic);
            if (stopping.load() && jobs.empty() &&
                !counters->active.load() && channel->stats().stopped)
            {
                counters->drainReady.store(true);
                boost::system::error_code ignored;
                arena::runtime::cancelTimer(poll, ignored);
            }
        }
        catch (...)
        {
            // Do not invent a business completion if transport work
            // fails.
            stopTransport();
        }
    }

    const Owner owner;
    Server::Config config;
    const Server::Handlers handlers;
    MultiplexedChannel::Limits limits;
    const std::size_t maxAwaitingResults;
    const std::shared_ptr<Counters> counters;
    logging::TraceSource* traceSource{nullptr};
    std::unique_ptr<MultiplexedChannel> channel;
    boost::asio::steady_timer poll;
    std::mutex ingress;
    bool started{false}, wakePending{false};
    // Shared notifications carry IDs only, with capacity fixed at
    // startup.
    std::vector<std::uint64_t> notifiedJobs;
    bool scanNotifications{false};
    std::atomic<bool> stopping{false};
    // All remaining mutable fields belong exclusively to owner.
    std::vector<std::uint64_t> drainingNotifications;
    std::map<std::uint64_t, std::shared_ptr<Job>> jobs;
    std::uint64_t lastRequestId{0};
    bool channelStarted{false}, pollPending{false}, pumping{false};
};

MultiplexedServer::MultiplexedServer(
    Tcp::socket socket,
    Server::Config config,
    Server::Handlers handlers,
    MultiplexedChannel::Limits limits,
    std::size_t maxAwaitingResults
)
{
    auto owner = boost::asio::make_strand(socket.get_executor());
    m_state = std::make_shared<State>(
        std::move(owner),
        std::move(config),
        std::move(handlers),
        limits,
        maxAwaitingResults
    );
    m_state->attach(std::move(socket));
}
MultiplexedServer::~MultiplexedServer() noexcept
{
    stop();
}
void MultiplexedServer::start()
{
    m_state->start();
}
void MultiplexedServer::stop() noexcept
{
    m_state->stop();
}
MultiplexedServer::Stats MultiplexedServer::stats() const noexcept
{
    return m_state->stats();
}
} // namespace arena::internal_rpc
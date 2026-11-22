/** @file
 * @brief Implements bounded request state independently of
 * frame/protobuf codecs.
 */
#include "net/RequestDispatcher.h"

#include <algorithm>
#include <array>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>
#include <thread>
#include <unordered_map>
#include <utility>

#include "net/RequestExecution.h"

#include "logging/StructuredLog.h"
#include "rpc.pb.h"
#include "runtime/OwnerScheduler.h"
#include "tracing/Tracer.h"

namespace service::gateway
{
namespace
{
/** @brief Maps public results to the existing diagnostic taxonomy.
 * The exact public result remains available independently.
 */
arena::rpc::Status diagnosticStatus(ErrorCode code) noexcept
{
    switch (code)
    {
    case arena::protocol::ERR_OK:
        return arena::rpc::OK;
    case arena::protocol::ERR_UNKNOWN_MESSAGE:
        return arena::rpc::NOT_FOUND;
    case arena::protocol::ERR_INVALID_REQUEST:
        return arena::rpc::INVALID_ARGUMENT;
    case arena::protocol::ERR_UNAUTHENTICATED:
        return arena::rpc::UNAUTHENTICATED;
    case arena::protocol::ERR_TIMEOUT:
        return arena::rpc::DEADLINE_EXCEEDED;
    case arena::protocol::ERR_TOO_MANY_REQUESTS:
        return arena::rpc::OVERLOADED;
    case arena::protocol::ERR_DUPLICATE_REQUEST:
    case arena::protocol::ERR_BUSINESS_FAILURE:
        return arena::rpc::CONFLICT;
    case arena::protocol::ERR_UNAVAILABLE:
        return arena::rpc::UNAVAILABLE;
    default:
        return arena::rpc::INTERNAL;
    }
}
} // namespace

struct RequestDispatcher::State
{
    explicit State(std::size_t maximum)
        : maxPendingRequests(maximum)
    {
    }
    /// Immutable count budget for this connection, independent of
    /// packet and byte limits.
    const std::size_t maxPendingRequests;
    using Deadline = arena::runtime::OwnerClock::time_point;
    struct Pending
    {
        ReplyMetadata metadata;
        std::uint64_t generation;
        Deadline deadline;
        /// Only the connection owner may finish the public span.
        arena::tracing::Span span;
    };

    ConnectionContext::Ptr context;
    std::shared_ptr<const MessageRegistry> registry;
    ReplySink reply;
    std::shared_ptr<spdlog::logger> logger;
    std::shared_ptr<RoomInputLog> inputLog;
    /// Shared bounded opt-in sink. The process closes it after owners
    /// drain.
    std::shared_ptr<arena::logging::StructuredLog> diagnostics;
    std::shared_ptr<arena::tracing::Tracer> tracer;
    RequestAdmission admission;
    /// Process nonce qualified before this dispatcher admits
    /// requests.
    arena::logging::TraceSource* traces{nullptr};
    const std::thread::id owner{std::this_thread::get_id()};
    std::unordered_map<std::uint64_t, Pending> pending;
    std::uint64_t generation{0};
    /// One owner timer covers the earliest outstanding deadline.
    arena::runtime::OwnerTimer deadlineTimer;
    std::optional<Deadline> wakeDeadline;
    std::uint64_t deadlineGeneration{0};
    bool stopped{false};
    bool draining{false};
    unsigned replyDepth{0};
    // The host supplies a weak owner endpoint; no channel reference
    // is retained.
    std::function<void()> drained;

    void notifyDrained()
    {
        if (!stopped && draining && pending.empty() && !replyDepth)
        {
            clearDeadline();
            if (auto callback = std::exchange(drained, {}))
                callback();
        }
    }

    struct CompletionScope
    {
        State& state;
        explicit CompletionScope(State& owner)
            : state(owner)
        {
            ++state.replyDepth;
        }
        ~CompletionScope()
        {
            --state.replyDepth;
            try
            {
                state.notifyDrained();
            }
            catch (...)
            {
            }
        }
    };

    void logLegacyRequest(
        std::string_view event,
        const RequestMessage& request,
        ErrorCode code,
        std::string_view outcome = "reply"
    ) noexcept
    {
        if (diagnostics)
            return;
        try
        {
            logger->info(
                "event={} connection_id={} request_id={} msg_id={} "
                "code={} outcome={}",
                event,
                request.connectionId,
                request.requestId,
                request.msgId,
                static_cast<int>(code),
                outcome
            );
        }
        catch (...)
        {
        }
    }

    void logPublicResult(
        const ReplyMetadata& metadata,
        ErrorCode code,
        RoomInputLog::Outcome outcome
    ) noexcept
    {
        if (!diagnostics)
            return;
        const auto& request = *metadata.request;
        // Forwarded calls already own a root. Admission rejections
        // never start business work and receive a root here.
        const auto trace = request.execution
                               ? arena::logging::readTraceId(
                                     request.execution->correlationId(
                                     )
                                 )
                               : traces->next();
        if (!trace)
            return;
        const auto recordedCode = code == arena::protocol::ERR_OK
                                      ? code
                                      : normalizeErrorCode(code);
        const auto messageId = arena::protocol::MsgId_IsValid(
                                   static_cast<int>(request.msgId)
                               )
                                   ? request.msgId
                                   : 0;
        arena::logging::TypedEvent event;
        event.kind = arena::logging::Kind::PublicResult;
        event.operation = arena::logging::Operation::Connection;
        event.requestId = trace->requestId();
        event.trace = *trace;
        event.status = outcome == RoomInputLog::Outcome::Cancelled
                           ? arena::rpc::CANCELLED
                           : diagnosticStatus(recordedCode);
        event.timestampUnixMs = std::max<std::int64_t>(
            0,
            std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::system_clock::now().time_since_epoch()
            )
                .count()
        );
        event.durationNs = std::max<std::int64_t>(
            0,
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                arena::runtime::OwnerClock::now() -
                metadata.diagnosticStart
            )
                .count()
        );
        event.publicResponse = arena::logging::PublicResponse{
            request.requestId,
            messageId,
            static_cast<std::uint32_t>(recordedCode)};
        diagnostics->emit(event);
    }

    void logEnd(
        const ReplyMetadata& metadata,
        ErrorCode code,
        RoomInputLog::Outcome outcome = RoomInputLog::Outcome::Reply
    ) noexcept
    {
        const auto& request = *metadata.request;
        logPublicResult(metadata, code, outcome);
        const auto spelling = outcome == RoomInputLog::Outcome::Reply
                                  ? "reply"
                                  : "cancelled";
        if (!inputLog || !metadata.inputLogTicket.tracked())
        {
            logLegacyRequest("request_end", request, code, spelling);
            return;
        }
        // Keep RoomInput totals when the structured sink owns detail.
        if (!inputLog->finish(
                metadata.inputLogTicket,
                code,
                outcome,
                RoomInputLog::Clock::now(),
                diagnostics ? RoomInputLog::PairOutput::Disabled
                            : RoomInputLog::PairOutput::Enabled
            ))
            return;
        try
        {
            // Sampling retains a whole pair. Original receipt time is
            // explicit because the start is emitted at the ending.
            logger->info(
                "event=request_start connection_id={} request_id={} "
                "msg_id={} "
                "code=0 outcome=reply deferred=1 "
                "started_monotonic_ns={}",
                request.connectionId,
                request.requestId,
                request.msgId,
                metadata.inputLogTicket.startedNanos()
            );
            logger->info(
                "event=request_end connection_id={} request_id={} "
                "msg_id={} "
                "code={} outcome={} deferred=1 "
                "started_monotonic_ns={}",
                request.connectionId,
                request.requestId,
                request.msgId,
                static_cast<int>(code),
                spelling,
                metadata.inputLogTicket.startedNanos()
            );
        }
        catch (...)
        {
            inputLog->recordLogFailure();
        }
    }

    void respond(
        ConnectionChannel& channel,
        const ReplyMetadata& metadata,
        MessageReply result,
        arena::tracing::Span& span
    )
    {
        if (!channel.connected() || context->session->superseded())
        {
            span.finish(true);
            logEnd(
                metadata,
                arena::protocol::ERR_OK,
                RoomInputLog::Outcome::Cancelled
            );
            return;
        }
        ++replyDepth;
        ErrorCode code;
        try
        {
            code = reply(channel, metadata, std::move(result));
        }
        catch (...)
        {
            --replyDepth;
            span.finish(true);
            logPublicResult(
                metadata,
                arena::protocol::ERR_INTERNAL,
                RoomInputLog::Outcome::Reply
            );
            throw;
        }
        --replyDepth;
        span.finish(code != arena::protocol::ERR_OK);
        logEnd(metadata, code);
    }

    void finish(
        ConnectionChannel& channel,
        std::uint64_t id,
        std::uint64_t ticket,
        RequestExecution::OwnerAction action,
        bool cancelled = false
    )
    {
        const auto found = pending.find(id);
        if (stopped || found == pending.end() ||
            found->second.generation != ticket)
            return;
        // Removing the pending entry must not let a reentrant drain
        // overtake the owner action or its accepted reply.
        CompletionScope completion(*this);
        auto entry = std::move(found->second);
        pending.erase(found);
        const bool expired = arena::runtime::OwnerClock::now() >=
                             entry.deadline;
        const bool disconnected = !channel.connected() ||
                                  context->session->superseded();
        entry.metadata.request->execution->retire(
            cancelled || expired || disconnected
        );
        // Cancellation can reenter the host and close it inline.
        if (stopped || !channel.connected() ||
            context->session->superseded())
        {
            entry.span.finish(true);
            logEnd(
                entry.metadata,
                arena::protocol::ERR_OK,
                RoomInputLog::Outcome::Cancelled
            );
            return;
        }
        MessageReply result = std::unexpected(
            arena::protocol::ERR_TIMEOUT
        );
        if (!expired)
        {
            try
            {
                result = action();
            }
            catch (const BusinessError& error)
            {
                result = std::unexpected(error.code());
            }
            catch (...)
            {
                result = std::unexpected(arena::protocol::ERR_INTERNAL
                );
            }
        }
        respond(
            channel,
            entry.metadata,
            std::move(result),
            entry.span
        );
        notifyDrained();
    }

    /// Cancels the timer and fences a callback already ready to run.
    void clearDeadline() noexcept
    {
        wakeDeadline.reset();
        deadlineTimer.reset();
    }

    /// Keeps an earlier wake even if its original request completed.
    void armDeadline(
        ConnectionChannel& channel,
        const std::weak_ptr<State>& weak,
        Deadline deadline
    )
    {
        if (wakeDeadline && *wakeDeadline <= deadline)
            return;
        if (deadlineGeneration ==
            std::numeric_limits<std::uint64_t>::max())
            throw std::overflow_error(
                "request deadline generations exhausted"
            );
        const auto ticket = deadlineGeneration + 1;
        auto next = channel.scheduleAt(
            deadline,
            [weak, ticket](ConnectionChannel& owner)
            {
                if (auto state = weak.lock();
                    state && state->wakeDeadline &&
                    state->deadlineGeneration == ticket)
                    state->expireDeadlines(owner, weak);
            }
        );
        deadlineGeneration = ticket;
        wakeDeadline = deadline;
        deadlineTimer = std::move(next);
    }

    /// Expires a bounded snapshot and schedules the next live
    /// deadline.
    void expireDeadlines(
        ConnectionChannel& channel, std::weak_ptr<State> weak
    )
    {
        const auto through = std::max(
            *wakeDeadline,
            arena::runtime::OwnerClock::now()
        );
        clearDeadline();
        struct Expired
        {
            Deadline deadline;
            std::uint64_t generation;
            std::uint64_t id;
        };
        std::array<Expired, kMaxConfiguredPendingRequests> expired;
        std::size_t count = 0;
        for (const auto& [id, request] : pending)
            if (request.deadline <= through)
                expired[count++] = {
                    request.deadline,
                    request.generation,
                    id};
        // Cancel/reply hooks may reenter the dispatcher. Retain only
        // immutable keys and let finish recheck the current
        // generation.
        std::sort(
            expired.begin(),
            expired.begin() + count,
            [](const auto& a, const auto& b)
            {
                if (a.deadline != b.deadline)
                    return a.deadline < b.deadline;
                return a.generation < b.generation;
            }
        );
        for (std::size_t i = 0; i < count; ++i)
            finish(
                channel,
                expired[i].id,
                expired[i].generation,
                []() -> MessageReply {
                    return std::unexpected(
                        arena::protocol::ERR_TIMEOUT
                    );
                },
                true
            );

        if (stopped || !channel.connected() || pending.empty())
            return;
        auto next = Deadline::max();
        for (const auto& [id, request] : pending)
        {
            (void)id;
            next = std::min(next, request.deadline);
        }
        armDeadline(channel, weak, next);
    }

    void stop() noexcept
    {
        if (stopped)
            return;
        stopped = true;
        clearDeadline();
        drained = {};
        // Cancellation hooks may reenter shutdown. Remove all entries
        // before invoking them and never hold an iterator across one.
        auto cancelled = std::move(pending);
        pending.clear();
        for (auto& [id, entry] : cancelled)
        {
            (void)id;
            entry.metadata.request->execution->retire(true);
            entry.span.finish(true);
            logEnd(
                entry.metadata,
                arena::protocol::ERR_OK,
                RoomInputLog::Outcome::Cancelled
            );
        }
    }
};

RequestDispatcher::RequestDispatcher(
    ConnectionContext::Ptr context,
    std::shared_ptr<const MessageRegistry> registry,
    ReplySink sink,
    std::shared_ptr<spdlog::logger> logger,
    RequestAdmission admission,
    std::size_t maxPendingRequests,
    std::shared_ptr<RoomInputLog> inputLog,
    std::shared_ptr<arena::logging::StructuredLog> diagnostics,
    std::shared_ptr<arena::tracing::Tracer> tracer
)
{
    if (!maxPendingRequests ||
        maxPendingRequests > kMaxConfiguredPendingRequests)
        throw std::invalid_argument(
            "invalid per-connection pending request limit"
        );
    if (!context || !registry || !registry->sealed() || !sink)
        throw std::invalid_argument("dispatcher requires context, "
                                    "sealed registry and reply sink");
    auto& traces = arena::logging::processTraceSource();
    m_state = std::make_shared<State>(maxPendingRequests);
    m_state->traces = &traces;
    m_state->admission = std::move(admission);
    m_state->context = std::move(context);
    m_state->registry = std::move(registry);
    m_state->reply = std::move(sink);
    m_state->logger = logger ? std::move(logger)
                             : spdlog::default_logger();
    m_state->inputLog = std::move(inputLog);
    m_state->diagnostics = std::move(diagnostics);
    m_state->tracer = std::move(tracer);
}

RequestDispatcher::~RequestDispatcher()
{
    stop();
}

void RequestDispatcher::stop() noexcept
{
    m_state->stop();
}

void RequestDispatcher::drain(std::function<void()> drained)
{
    if (std::this_thread::get_id() != m_state->owner)
        throw std::logic_error(
            "request drain requires connection owner"
        );
    if (m_state->stopped || m_state->draining)
        return;
    if (!drained)
        throw std::invalid_argument(
            "request drain requires completion callback"
        );
    m_state->draining = true;
    m_state->drained = std::move(drained);
    m_state->notifyDrained();
}

void RequestDispatcher::dispatch(
    ConnectionChannel& channel,
    RequestMessage decoded,
    std::uint32_t wireRequestId,
    bool explicitMsgId,
    bool validRequest
)
{
    if (std::this_thread::get_id() != m_state->owner)
        throw std::logic_error(
            "request dispatcher requires connection owner"
        );
    if (m_state->stopped || m_state->draining || !channel.connected())
        return;
    if (channel.id() != m_state->context->connectionId ||
        decoded.connectionId != channel.id())
        throw std::invalid_argument(
            "request belongs to another connection"
        );
    if (m_state->context->session->superseded())
    {
        m_state->context->rejections->record(
            RejectionReason::Unauthenticated
        );
        channel.close();
        return;
    }
    if (const auto found = m_state->pending.find(decoded.requestId);
        found != m_state->pending.end())
    {
        m_state->finish(
            channel,
            decoded.requestId,
            found->second.generation,
            []() -> MessageReply {
                return std::unexpected(
                    arena::protocol::ERR_DUPLICATE_REQUEST
                );
            },
            true
        );
        return;
    }
    auto owned = std::make_shared<RequestMessage>(std::move(decoded));
    ReplyMetadata metadata{owned, wireRequestId, explicitMsgId};
    const auto& request = metadata.request;
    arena::tracing::Span span;
    if (m_state->tracer)
    {
        const auto name = publicTraceSpanName(request->msgId);
        if (!name.empty())
            span = m_state->tracer->start(
                name,
                arena::tracing::SpanKind::Server
            );
    }
    if (m_state->diagnostics)
        metadata.diagnosticStart = arena::runtime::OwnerClock::now();
    if (m_state->inputLog && validRequest &&
        request->msgId == arena::protocol::MSG_ROOM_INPUT_REQUEST &&
        request->envelope.has_room_input_request())
        metadata.inputLogTicket = m_state->inputLog->begin();
    if (!metadata.inputLogTicket.tracked())
        m_state->logLegacyRequest(
            "request_start",
            *request,
            arena::protocol::ERR_OK
        );
    const auto reject = [&](ErrorCode code)
    {
        m_state
            ->respond(channel, metadata, std::unexpected(code), span);
        m_state->notifyDrained();
    };
    if (!validRequest || !request->requestId)
        return reject(arena::protocol::ERR_INVALID_REQUEST);
    if (m_state->admission)
    {
        bool allowed = false;
        try
        {
            allowed = m_state->admission(request->msgId);
        }
        catch (...)
        {
        }
        if (!allowed)
            return reject(arena::protocol::ERR_UNAVAILABLE);
    }
    const auto* route = m_state->registry->find(request->msgId);
    if (!route)
        return reject(arena::protocol::ERR_UNKNOWN_MESSAGE);
    const auto login = m_state->context->session->loginState();
    if (login == ConnectionSession::LoginState::Expired ||
        (route->options.requiresAuthentication &&
         login != ConnectionSession::LoginState::Authenticated))
        return reject(arena::protocol::ERR_UNAUTHENTICATED);
    if (m_state->pending.size() >= m_state->maxPendingRequests)
    {
        if (request->msgId == arena::protocol::MSG_ROOM_INPUT_REQUEST)
            m_state->context->rejections->record(
                RejectionReason::RoomInputPendingLimit
            );
        return reject(arena::protocol::ERR_TOO_MANY_REQUESTS);
    }
    if (m_state->generation ==
        std::numeric_limits<std::uint64_t>::max())
        return reject(arena::protocol::ERR_UNAVAILABLE);

    const auto id = request->requestId;
    const auto ticket = ++m_state->generation;
    const auto deadline = arena::runtime::OwnerClock::now() +
                          route->options.timeout;
    const std::weak_ptr<State> weak = m_state;
    const auto trace = m_state->traces->next();
    if (!trace)
        return reject(arena::protocol::ERR_UNAVAILABLE);
    auto execution = std::make_shared<RequestExecution>(
        deadline,
        std::string(trace->view()),
        [weak, post = channel.poster(), id, ticket](
            RequestExecution::OwnerAction action
        )
        {
            // Business threads retain only a weak state and the
            // bounded owner endpoint, never a borrowed channel.
            return post(
                [weak, id, ticket, action = std::move(action)](
                    ConnectionChannel& owner
                ) mutable
                {
                    if (auto state = weak.lock())
                        state->finish(
                            owner,
                            id,
                            ticket,
                            std::move(action)
                        );
                }
            );
        },
        span.context()
    );
    // Attach execution before publishing the request to the handler.
    owned->execution = execution;
    m_state->pending.emplace(
        id,
        State::Pending{metadata, ticket, deadline, std::move(span)}
    );
    const RequestCompletion complete =
        [execution](MessageReply result)
    { execution->complete(std::move(result)); };
    try
    {
        m_state->armDeadline(channel, weak, deadline);
    }
    catch (...)
    {
        // Without a timer, a rejected mailbox post could otherwise
        // leave an admitted request permanently pending.
        m_state->finish(
            channel,
            id,
            ticket,
            []() -> MessageReply {
                return std::unexpected(arena::protocol::ERR_INTERNAL);
            },
            true
        );
        return;
    }
    try
    {
        if (m_state->inputLog && metadata.inputLogTicket.tracked())
            m_state->inputLog->recordHandler();
        else
            m_state->logLegacyRequest(
                "request_handler",
                *owned,
                arena::protocol::ERR_OK
            );
        route->handler(std::move(owned), complete);
    }
    catch (const BusinessError& error)
    {
        complete(std::unexpected(error.code()));
    }
    catch (...)
    {
        complete(std::unexpected(arena::protocol::ERR_INTERNAL));
    }
}
} // namespace service::gateway

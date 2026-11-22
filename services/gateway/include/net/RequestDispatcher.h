/** @file
 * @brief Manages owner-thread request admission, deadlines and
 * once-only completion.
 */
#pragma once

#include <memory>

#include <spdlog/spdlog.h>

#include "net/ConnectionChannel.h"
#include "net/MessageRegistry.h"
#include "net/RoomInputLog.h"

namespace arena::logging
{
class StructuredLog;
}
namespace arena::tracing
{
class Tracer;
}

namespace service::gateway
{
/** @brief Carries correlation data from protocol decoding to reply
 * encoding. */
struct ReplyMetadata
{
    /// Owning request retained until completion, timeout or
    /// disconnect.
    std::shared_ptr<const RequestMessage> request;
    /// Outer 32-bit correlation ID preserved independently of
    /// protobuf ID.
    std::uint32_t wireRequestId;
    /// Legacy clients require zero response msg_id when it was
    /// omitted.
    bool explicitMsgId;
    /// Deferred legacy diagnostics do not retain another request.
    mutable RoomInputLog::Ticket inputLogTicket{};
    /// Monotonic observation start set only for an enabled sink.
    std::chrono::steady_clock::time_point diagnosticStart{};
};

// The protocol owns encoding; return the error actually sent for
// structured logs.
using ReplySink = std::function<ErrorCode(
    ConnectionChannel&, const ReplyMetadata&, MessageReply
)>;

/// Process readiness checked only before a decoded request is
/// admitted.
using RequestAdmission = std::function<bool(std::uint32_t)>;

/** @brief Tracks owner-thread requests without retaining a socket or
 * channel.
 *
 * Business completions retain a weak state and bounded owner posting
 * handle. Duplicate or late completions cannot finish a reused
 * request ID. Owner-lazy actions and downstream cancellation share
 * this generation fence. Mailbox saturation leaves the request
 * pending until its existing deadline expires; the count bound does
 * not constrain memory allocated by a business handler.
 */
class RequestDispatcher final
{
public:
    /// Existing default count, independent of frame and owner mailbox
    /// limits.
    static constexpr std::size_t kMaxPendingRequests = 64;
    /// Inclusive ceiling for an explicitly configured per-connection
    /// count.
    static constexpr std::size_t kMaxConfiguredPendingRequests = 1024;
    RequestDispatcher(
        ConnectionContext::Ptr,
        std::shared_ptr<const MessageRegistry>,
        ReplySink,
        std::shared_ptr<spdlog::logger> logger = {},
        RequestAdmission admission = {},
        std::size_t maxPendingRequests = kMaxPendingRequests,
        std::shared_ptr<RoomInputLog> inputLog = {},
        std::shared_ptr<arena::logging::StructuredLog> diagnostics =
            {},
        std::shared_ptr<arena::tracing::Tracer> tracer = {}
    );
    ~RequestDispatcher();
    RequestDispatcher(const RequestDispatcher&) = delete;
    RequestDispatcher& operator=(const RequestDispatcher&) = delete;

    /**
     * @brief Takes ownership of a decoded request on the connection
     * owner.
     * @param[in] channel Channel that delivered the request.
     * @param[in] decoded Request data independent of the read buffer.
     * @param[in] wireRequestId Correlation ID from the packet header.
     * @param[in] explicitMsgId Whether the envelope specified its
     * message ID.
     * @param[in] validRequest Whether the frame type and payload
     * match.
     */
    void dispatch(
        ConnectionChannel& channel,
        RequestMessage decoded,
        std::uint32_t wireRequestId,
        bool explicitMsgId,
        bool validRequest
    );
    /** @brief Refuses new requests and notifies after pending replies
     * enqueue.
     * @param[in] drained Owner-thread callback; repeated drain calls
     * are ignored.
     */
    void drain(std::function<void()> drained);
    /** @brief Cancels pending work before the channel and scheduler
     * disappear. */
    void stop() noexcept;

private:
    struct State;
    /// Pending requests retained only by the owner; completion
    /// callbacks are weak.
    std::shared_ptr<State> m_state;
};
} // namespace service::gateway

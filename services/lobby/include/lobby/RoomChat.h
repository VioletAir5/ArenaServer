/** @file
 * @brief Owner-thread room chat with bounded pending delivery and
 * typed audit.
 */
#pragma once

#include <chrono>
#include <cstdint>
#include <functional>
#include <list>
#include <memory>
#include <span>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace service::lobby
{
using ChatClock = std::chrono::steady_clock;

/** @brief Current authorization sampled by the Lobby, independent of
 * wire claims. */
struct ChatPeer
{
    std::uint64_t player, sessionEpoch, room, membershipEpoch;
    bool online;
};

enum class ChatScope
{
    Room,
    Direct
};
enum class ChatStatus
{
    Accepted,
    Invalid,
    Forbidden,
    Offline,
    RateLimited,
    Full,
    AuditUnavailable
};

struct ChatAudit
{
    /// Process-local event identity, independent of public request
    /// IDs.
    std::uint64_t event;
    std::uint64_t actor, target;
    ChatScope scope;
    ChatStatus status;
};

struct ChatReceipt
{
    ChatStatus status;
    std::uint64_t event{0};
};

struct ChatMessage
{
    std::uint64_t event, actor, target;
    ChatScope scope;
    std::string body;
};

/** @brief One ephemeral Lobby owner. The audit callback receives no
 * body. Polling consumes messages at most once from the current
 * transport.
 */
class RoomChat final
{
public:
    struct Limits
    {
        std::size_t accounts{8192}, pending{4096}, roomPending{512};
        std::size_t inbox{32}, roomRecipients{64}, burst{5};
        std::chrono::milliseconds refill{200}, idleRetention{300000},
            lifetime{30000};
    };
    /// A synchronous metadata sink returns true after accepting one
    /// event. The sink runs on the owner thread and must not reenter
    /// RoomChat.
    using Audit = std::function<bool(const ChatAudit&)>;

    static constexpr std::size_t maxBodyBytes = 512;
    static constexpr std::size_t maxPollMessages = 8;

    explicit RoomChat(Limits, Audit);
    RoomChat(const RoomChat&) = delete;
    RoomChat& operator=(const RoomChat&) = delete;

    /** @brief Request one channel delivery or one direct recipient
     * within the room. The caller provides only recipients from its
     * trusted membership view.
     */
    ChatReceipt send(
        ChatPeer actor,
        ChatScope,
        std::uint64_t target,
        std::string_view body,
        std::span<const ChatPeer>,
        ChatClock::time_point now
    );

    /** @brief Takes a bounded inbox prefix. Old session or room mail
     * is discarded. */
    std::vector<std::shared_ptr<const ChatMessage>>
    poll(ChatPeer, ChatClock::time_point now);

private:
    struct Bucket
    {
        std::uint64_t player;
        std::size_t tokens;
        ChatClock::time_point refillAt, touched;
    };
    struct Delivery
    {
        ChatPeer destination;
        std::shared_ptr<const ChatMessage> message;
        ChatClock::time_point at;
    };

    bool consume(std::uint64_t player, ChatClock::time_point);
    ChatClock::time_point advance(ChatClock::time_point);
    void remove(const Delivery&);
    void sweep(ChatClock::time_point);

    const Limits m_limits;
    const Audit m_audit;
    std::uint64_t m_nextEvent{0};
    ChatClock::time_point m_now{}, m_lastSweep{};
    /// Same TTL and monotonic use order make eviction independent of
    /// player activity.
    std::list<Bucket> m_idle;
    std::unordered_map<std::uint64_t, std::list<Bucket>::iterator>
        m_buckets;
    std::unordered_map<std::uint64_t, std::vector<Delivery>>
        m_inboxes;
    std::unordered_map<std::uint64_t, std::size_t> m_channelPending;
    std::size_t m_pending{0};
};
} // namespace service::lobby

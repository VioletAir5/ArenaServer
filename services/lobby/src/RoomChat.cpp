#include "lobby/RoomChat.h"

#include <algorithm>
#include <limits>
#include <stdexcept>
#include <utility>

namespace service::lobby
{
namespace
{
bool active(ChatPeer peer)
{
    return peer.online && peer.player && peer.sessionEpoch &&
           peer.room && peer.membershipEpoch;
}

bool sameBinding(ChatPeer current, ChatPeer pending)
{
    return current.player == pending.player &&
           current.sessionEpoch == pending.sessionEpoch &&
           current.room == pending.room &&
           current.membershipEpoch == pending.membershipEpoch;
}

bool validBody(std::string_view text)
{
    if (text.empty() || text.size() > RoomChat::maxBodyBytes)
        return false;
    for (std::size_t offset = 0; offset < text.size();)
    {
        const auto head = static_cast<unsigned char>(text[offset++]);
        if (head < 0x80)
        {
            if (head < 0x20 || head == 0x7f)
                return false;
            continue;
        }
        const int length = head >= 0xc2 && head <= 0xdf   ? 1
                           : head >= 0xe0 && head <= 0xef ? 2
                           : head >= 0xf0 && head <= 0xf4 ? 3
                                                          : 0;
        if (!length ||
            static_cast<std::size_t>(length) > text.size() - offset)
            return false;
        const auto next = static_cast<unsigned char>(text[offset]);
        if ((head == 0xe0 && next < 0xa0) ||
            (head == 0xed && next >= 0xa0) ||
            (head == 0xf0 && next < 0x90) ||
            (head == 0xf4 && next >= 0x90))
            return false;
        for (int i = 0; i < length; ++i)
            if ((static_cast<unsigned char>(text[offset++]) & 0xc0) !=
                0x80)
                return false;
    }
    return true;
}
} // namespace

RoomChat::RoomChat(Limits limits, Audit audit)
    : m_limits(limits)
    , m_audit(std::move(audit))
{
    using namespace std::chrono_literals;
    const auto idleRefills = limits.refill > 0ms &&
                                     limits.idleRetention > 0ms
                                 ? limits.idleRetention /
                                       limits.refill
                                 : 0;
    if (!limits.accounts || !limits.pending || !limits.roomPending ||
        !limits.inbox || !limits.roomRecipients || !limits.burst ||
        limits.refill <= 0ms || limits.lifetime <= 0ms ||
        static_cast<std::uintmax_t>(idleRefills) < limits.burst ||
        !m_audit)
        throw std::invalid_argument(
            "invalid chat limits or audit sink"
        );
}

ChatClock::time_point RoomChat::advance(ChatClock::time_point sampled)
{
    // Reconnecting or observing a clock regression never refills the
    // bucket.
    m_now = std::max(m_now, sampled);
    return m_now;
}

bool RoomChat::consume(std::uint64_t id, ChatClock::time_point now)
{
    while (!m_idle.empty() &&
           now - m_idle.front().touched >= m_limits.idleRetention)
    {
        m_buckets.erase(m_idle.front().player);
        m_idle.pop_front();
    }
    auto found = m_buckets.find(id);
    if (found == m_buckets.end())
    {
        if (m_buckets.size() == m_limits.accounts)
            return false;
        m_idle.push_back({id, m_limits.burst, now, now});
        try
        {
            found = m_buckets.emplace(id, std::prev(m_idle.end()))
                        .first;
        }
        catch (...)
        {
            m_idle.pop_back();
            throw;
        }
    }
    auto& bucket = *found->second;
    const auto count = (now - bucket.refillAt) / m_limits.refill;
    const auto refill = static_cast<std::size_t>(count);
    bucket.tokens += std::min(refill, m_limits.burst - bucket.tokens);
    bucket.refillAt += m_limits.refill * count;
    bucket.touched = now;
    m_idle.splice(m_idle.end(), m_idle, found->second);
    if (!bucket.tokens)
        return false;
    --bucket.tokens;
    return true;
}

void RoomChat::remove(const Delivery& delivery)
{
    --m_pending;
    if (delivery.message->scope == ChatScope::Room)
    {
        const auto size = m_channelPending.find(
            delivery.message->target
        );
        if (!--size->second)
            m_channelPending.erase(size);
    }
}

void RoomChat::sweep(ChatClock::time_point now)
{
    using namespace std::chrono_literals;
    if (now - m_lastSweep < 1s)
        return;
    m_lastSweep = now;
    for (auto inbox = m_inboxes.begin(); inbox != m_inboxes.end();)
    {
        std::erase_if(
            inbox->second,
            [&](const Delivery& delivery)
            {
                if (now - delivery.at < m_limits.lifetime)
                    return false;
                remove(delivery);
                return true;
            }
        );
        if (inbox->second.empty())
            inbox = m_inboxes.erase(inbox);
        else
            ++inbox;
    }
}

ChatReceipt RoomChat::send(
    ChatPeer actor,
    ChatScope scope,
    std::uint64_t target,
    std::string_view body,
    std::span<const ChatPeer> peers,
    ChatClock::time_point now
)
{
    if (m_nextEvent == std::numeric_limits<std::uint64_t>::max())
        return {ChatStatus::Full};
    const auto event = ++m_nextEvent;
    const auto audited = [&](ChatStatus status)
    {
        try
        {
            if (m_audit({event, actor.player, target, scope, status}))
                return ChatReceipt{status, event};
        }
        catch (...)
        {
        }
        return ChatReceipt{ChatStatus::AuditUnavailable};
    };
    now = advance(now);
    if (!active(actor) || !target)
        return audited(ChatStatus::Forbidden);
    if (!consume(actor.player, now))
        return audited(ChatStatus::RateLimited);
    if ((scope != ChatScope::Room && scope != ChatScope::Direct) ||
        !validBody(body))
        return audited(ChatStatus::Invalid);
    if (scope == ChatScope::Room && actor.room != target)
        return audited(ChatStatus::Forbidden);
    if (peers.size() > m_limits.roomRecipients)
        return audited(ChatStatus::Full);

    sweep(now);
    std::vector<ChatPeer> receivers;
    for (const auto peer : peers)
    {
        if (peer.player == actor.player || peer.room != actor.room ||
            (scope == ChatScope::Direct && peer.player != target))
            continue;
        if (active(peer))
            receivers.push_back(peer);
    }
    if (receivers.empty())
        return audited(ChatStatus::Offline);
    std::sort(
        receivers.begin(),
        receivers.end(),
        [](auto a, auto b) { return a.player < b.player; }
    );
    if (std::adjacent_find(
            receivers.begin(),
            receivers.end(),
            [](auto a, auto b) { return a.player == b.player; }
        ) != receivers.end())
        return audited(ChatStatus::Forbidden);

    const auto roomCount = m_channelPending.find(target);
    const auto queued = roomCount == m_channelPending.end()
                            ? 0
                            : roomCount->second;
    if (receivers.size() > m_limits.pending - m_pending ||
        (scope == ChatScope::Room &&
         receivers.size() > m_limits.roomPending - queued))
        return audited(ChatStatus::Full);
    for (const auto peer : receivers)
    {
        const auto inbox = m_inboxes.find(peer.player);
        if (inbox != m_inboxes.end() &&
            inbox->second.size() >= m_limits.inbox)
            return audited(ChatStatus::Full);
    }

    auto message = std::make_shared<const ChatMessage>(ChatMessage{
        event,
        actor.player,
        target,
        scope,
        std::string(body)});
    const auto cleanup = [&]
    {
        for (const auto peer : receivers)
        {
            const auto empty = m_inboxes.find(peer.player);
            if (empty != m_inboxes.end() && empty->second.empty())
                m_inboxes.erase(empty);
        }
        const auto emptyRoom = m_channelPending.find(target);
        if (emptyRoom != m_channelPending.end() && !emptyRoom->second)
            m_channelPending.erase(emptyRoom);
    };
    try
    {
        // Reserve each mailbox before auditing acceptance.
        for (const auto peer : receivers)
        {
            auto& inbox = m_inboxes[peer.player];
            inbox.reserve(inbox.size() + 1);
        }
        if (scope == ChatScope::Room)
            m_channelPending.try_emplace(target, 0);
    }
    catch (...)
    {
        cleanup();
        throw;
    }
    const auto receipt = audited(ChatStatus::Accepted);
    if (receipt.status != ChatStatus::Accepted)
    {
        cleanup();
        return receipt;
    }
    for (const auto peer : receivers)
        m_inboxes.find(peer.player)
            ->second.push_back({peer, message, now});
    m_pending += receivers.size();
    if (scope == ChatScope::Room)
        m_channelPending.find(target)->second += receivers.size();
    return receipt;
}

std::vector<std::shared_ptr<const ChatMessage>>
RoomChat::poll(ChatPeer peer, ChatClock::time_point now)
{
    now = advance(now);
    sweep(now);
    if (!active(peer))
        return {};
    const auto inbox = m_inboxes.find(peer.player);
    if (inbox == m_inboxes.end())
        return {};
    std::vector<std::shared_ptr<const ChatMessage>> replies;
    replies.reserve(std::min(maxPollMessages, inbox->second.size()));
    std::erase_if(
        inbox->second,
        [&](const Delivery& delivery)
        {
            if (sameBinding(peer, delivery.destination) &&
                now - delivery.at < m_limits.lifetime)
            {
                if (replies.size() == maxPollMessages)
                    return false;
                replies.push_back(delivery.message);
            }
            remove(delivery);
            return true;
        }
    );
    if (inbox->second.empty())
        m_inboxes.erase(inbox);
    return replies;
}
} // namespace service::lobby

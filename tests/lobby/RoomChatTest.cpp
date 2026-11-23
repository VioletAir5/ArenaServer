#include "lobby/RoomChat.h"

#include <array>
#include <string>
#include <vector>

#include <gtest/gtest.h>

namespace
{
using namespace service::lobby;
using namespace std::chrono_literals;

ChatPeer peer(std::uint64_t player, std::uint64_t room = 1)
{
    return {player, 1, room, 1, true};
}
const auto now = ChatClock::time_point(1s);

TEST(RoomChatTest, RoomAndDirectOnlyReachCurrentAuthorizedRecipients)
{
    std::vector<ChatAudit> audit;
    RoomChat chat(
        {},
        [&](const auto& record)
        {
            audit.push_back(record);
            return true;
        }
    );
    const auto alice = peer(1), bob = peer(2), outsider = peer(3, 2);
    const std::array roster{alice, bob, outsider};
    const auto room = chat.send(
        alice,
        ChatScope::Room,
        1,
        "room message",
        roster,
        now
    );
    const auto direct = chat.send(
        alice,
        ChatScope::Direct,
        2,
        "direct message",
        roster,
        now
    );
    const auto denied = chat.send(
        alice,
        ChatScope::Direct,
        3,
        "private",
        roster,
        now
    );
    ASSERT_EQ(room.status, ChatStatus::Accepted);
    ASSERT_EQ(direct.status, ChatStatus::Accepted);
    EXPECT_EQ(denied.status, ChatStatus::Offline);
    EXPECT_TRUE(chat.poll(alice, now).empty());
    EXPECT_TRUE(chat.poll(outsider, now).empty());

    const auto messages = chat.poll(bob, now);
    ASSERT_EQ(messages.size(), 2u);
    EXPECT_EQ(messages[0]->target, 1u);
    EXPECT_EQ(messages[0]->body, "room message");
    EXPECT_EQ(messages[0]->event, room.event);
    EXPECT_EQ(messages[1]->scope, ChatScope::Direct);
    EXPECT_EQ(messages[1]->event, direct.event);
    EXPECT_TRUE(chat.poll(bob, now).empty());

    ASSERT_EQ(audit.size(), 3u);
    EXPECT_EQ(audit[0].event, room.event);
    EXPECT_EQ(audit[0].actor, alice.player);
    EXPECT_EQ(audit[1].target, bob.player);
    EXPECT_EQ(audit[2].status, ChatStatus::Offline);
    EXPECT_LT(audit[1].event, audit[2].event);
}

TEST(
    RoomChatTest,
    StableAccountQuotaDoesNotRefillOnReconnectOrClockRegression
)
{
    RoomChat::Limits limits;
    limits.burst = 2;
    RoomChat chat(limits, [](const auto&) { return true; });
    auto alice = peer(1);
    const auto bob = peer(2);
    const std::array peers{alice, bob};
    const auto send = [&](ChatClock::time_point at)
    {
        return chat
            .send(
                alice,
                ChatScope::Direct,
                bob.player,
                "hello",
                peers,
                at
            )
            .status;
    };
    EXPECT_EQ(send(now), ChatStatus::Accepted);
    EXPECT_EQ(send(now), ChatStatus::Accepted);
    ++alice.sessionEpoch;
    EXPECT_EQ(send(now), ChatStatus::RateLimited);
    EXPECT_EQ(send(now - 100ms), ChatStatus::RateLimited);
    EXPECT_EQ(send(now + 199ms), ChatStatus::RateLimited);
    EXPECT_EQ(send(now + 200ms), ChatStatus::Accepted);
    EXPECT_EQ(
        chat.send(
                bob,
                ChatScope::Direct,
                1,
                "reply",
                std::array{alice},
                now
        )
            .status,
        ChatStatus::Accepted
    );
}

TEST(RoomChatTest, BoundedRoomFanoutIsAtomicAndRetiresOnNewBinding)
{
    RoomChat::Limits limits;
    limits.roomPending = 3;
    limits.inbox = 2;
    limits.lifetime = 1s;
    RoomChat chat(limits, [](const auto&) { return true; });
    const auto alice = peer(1);
    auto bob = peer(2);
    const auto carol = peer(3);
    const std::array roster{alice, bob, carol};
    const auto send = [&](std::string_view body,
                          ChatClock::time_point at) {
        return chat.send(alice, ChatScope::Room, 1, body, roster, at);
    };
    EXPECT_EQ(
        send("before reconnect", now).status,
        ChatStatus::Accepted
    );
    EXPECT_EQ(send("too full", now).status, ChatStatus::Full);
    ++bob.sessionEpoch;
    EXPECT_TRUE(chat.poll(bob, now).empty());
    const auto carols = chat.poll(carol, now);
    ASSERT_EQ(carols.size(), 1u);
    EXPECT_EQ(carols[0]->body, "before reconnect");
    EXPECT_EQ(send("expires", now).status, ChatStatus::Accepted);
    EXPECT_TRUE(chat.poll(carol, now + 1s).empty());
    EXPECT_EQ(send("new", now + 1s).status, ChatStatus::Accepted);
}

TEST(RoomChatTest, AuditBackPressureLeavesNoBodyForDelivery)
{
    int calls = 0;
    RoomChat chat(
        {},
        [&](const auto& record)
        {
            EXPECT_EQ(record.actor, 1u);
            return ++calls > 1;
        }
    );
    const auto alice = peer(1), bob = peer(2);
    const std::array peers{alice, bob};
    auto failed = chat.send(
        alice,
        ChatScope::Direct,
        2,
        "audit-private",
        peers,
        now
    );
    EXPECT_EQ(failed.status, ChatStatus::AuditUnavailable);
    EXPECT_EQ(failed.event, 0u);
    EXPECT_TRUE(chat.poll(bob, now).empty());

    const auto sent = chat.send(
        alice,
        ChatScope::Direct,
        2,
        "admitted",
        peers,
        now
    );
    ASSERT_EQ(sent.status, ChatStatus::Accepted);
    const auto ready = chat.poll(bob, now);
    ASSERT_EQ(ready.size(), 1u);
    EXPECT_EQ(ready[0]->event, sent.event);
}

TEST(
    RoomChatTest,
    FullAccountTableRetiresIdleKeysWithoutResettingActiveQuota
)
{
    RoomChat::Limits limits;
    limits.accounts = 1;
    limits.burst = 1;
    limits.idleRetention = 1s;
    RoomChat chat(limits, [](const auto&) { return true; });
    const auto alice = peer(1), bob = peer(2);
    const std::array peers{alice, bob};
    EXPECT_EQ(
        chat.send(alice, ChatScope::Direct, 2, "first", peers, now)
            .status,
        ChatStatus::Accepted
    );
    EXPECT_EQ(
        chat.send(bob, ChatScope::Direct, 1, "bounded", peers, now)
            .status,
        ChatStatus::RateLimited
    );
    EXPECT_EQ(
        chat.send(bob, ChatScope::Direct, 1, "later", peers, now + 1s)
            .status,
        ChatStatus::Accepted
    );
}
TEST(RoomChatTest, IndependentAccountsKeepTheirQuotaAndAuditIdentity)
{
    std::vector<ChatAudit> audit;
    RoomChat chat(
        {},
        [&](const ChatAudit& record)
        {
            audit.push_back(record);
            return true;
        }
    );
    const auto busy = peer(1);
    const auto receiver = peer(2);
    const std::array roster{receiver};
    for (int i = 0; i < 5; ++i)
        ASSERT_EQ(
            chat.send(
                    busy,
                    ChatScope::Direct,
                    receiver.player,
                    "你好",
                    roster,
                    now
            )
                .status,
            ChatStatus::Accepted
        );
    ASSERT_EQ(chat.poll(receiver, now).size(), 5u);

    for (std::uint64_t player = 3; player < 1003; ++player)
    {
        const auto receipt = chat.send(
            peer(player),
            ChatScope::Direct,
            receiver.player,
            "你好",
            roster,
            now
        );
        ASSERT_EQ(receipt.status, ChatStatus::Accepted);
        const auto messages = chat.poll(receiver, now);
        ASSERT_EQ(messages.size(), 1u);
        EXPECT_EQ(messages.front()->event, receipt.event);
        EXPECT_EQ(messages.front()->body, "你好");
        EXPECT_EQ(audit.back().event, receipt.event);
        EXPECT_EQ(audit.back().actor, player);
        EXPECT_EQ(audit.back().target, receiver.player);
    }
    EXPECT_EQ(
        chat.send(
                busy,
                ChatScope::Direct,
                receiver.player,
                "limited",
                roster,
                now
        )
            .status,
        ChatStatus::RateLimited
    );
    EXPECT_EQ(audit.size(), 1006u);
}
} // namespace

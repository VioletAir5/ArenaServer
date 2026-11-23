#include "lobby/RoomSnapshotSync.h"

#include <string>
#include <utility>
#include <vector>

#include <gtest/gtest.h>

#include "lobby/Protocol.h"
#include "room/RoomActor.h"

namespace
{
namespace wire = arena::protocol;
using namespace service::lobby;
namespace room = service::room;
using arena::domain::PlayerId;
using arena::domain::RoomId;
using arena::domain::SessionId;

struct RoomSnapshotSyncTest : testing::Test
{
    RoomSnapshotStream stream{31, 2, 3, 4, 5};
    room::RoomActor actor{RoomId{31}, 2};
    RoomSnapshotSync server;
    std::vector<room::Member> roster;

    RoomSnapshotSyncTest()
    {
        for (std::uint64_t id = 1; id <= 9; ++id)
            roster.push_back({PlayerId{id}, SessionId{id + 30}, 5});
    }

    wire::RoomSnapshot step(std::vector<room::Input> inputs = {})
    {
        const auto result = actor.step(roster, std::move(inputs));
        wire::RoomSnapshot snapshot;
        encodeSnapshot(result.snapshot, 1'000'000, snapshot);
        return snapshot;
    }
};

TEST_F(RoomSnapshotSyncTest, AcknowledgedDeltaMatchesCanonicalState)
{
    RoomSnapshotReplica client;
    client.bind(stream);
    auto initial = server.update(stream, step(), client.request());
    ASSERT_TRUE(initial);
    ASSERT_TRUE(initial->has_full());
    ASSERT_EQ(client.apply(*initial), RoomSnapshotApply::Applied);
    ASSERT_TRUE(client.request().has_ack());

    roster.pop_back();
    const auto state = step({{roster.front(), 1, 1, 0}});
    auto next = server.update(stream, state, client.request());
    ASSERT_TRUE(next);
    ASSERT_TRUE(next->has_delta());
    EXPECT_EQ(next->delta().upsert_players_size(), 1);
    EXPECT_EQ(next->delta().removed_player_ids(0), 9U);
    ASSERT_EQ(client.apply(*next), RoomSnapshotApply::Applied);
    ASSERT_NE(client.state(), nullptr);
    EXPECT_EQ(
        client.state()->SerializeAsString(),
        state.SerializeAsString()
    );
    EXPECT_EQ(client.apply(*initial), RoomSnapshotApply::Ignored);
}

TEST_F(
    RoomSnapshotSyncTest, MissingBaselineRequestsFullAndRetainsState
)
{
    RoomSnapshotReplica client;
    client.bind(stream);
    const auto initial = server.update(
        stream,
        step(),
        client.request()
    );
    ASSERT_TRUE(initial);
    ASSERT_EQ(client.apply(*initial), RoomSnapshotApply::Applied);
    const auto oldChecksum = client.state()->checksum();
    const auto middle = server
                            .update(stream, step(), client.request());
    ASSERT_TRUE(middle);
    RoomSnapshotReplica ahead;
    ahead.bind(stream);
    ASSERT_EQ(ahead.apply(*initial), RoomSnapshotApply::Applied);
    ASSERT_EQ(ahead.apply(*middle), RoomSnapshotApply::Applied);
    const auto fresh = step();
    const auto delta = server.update(stream, fresh, ahead.request());
    ASSERT_TRUE(delta);
    ASSERT_TRUE(delta->has_delta());
    EXPECT_EQ(client.apply(*delta), RoomSnapshotApply::NeedsFull);
    EXPECT_FALSE(client.request().has_ack());
    EXPECT_EQ(client.state()->checksum(), oldChecksum);
    const auto full = server.update(stream, fresh, client.request());
    ASSERT_TRUE(full);
    ASSERT_TRUE(full->has_full());
    EXPECT_EQ(client.apply(*full), RoomSnapshotApply::Applied);
    EXPECT_EQ(client.state()->checksum(), fresh.checksum());
}

TEST_F(
    RoomSnapshotSyncTest, MovementCreditSurvivesFullAndDeltaUpdates
)
{
    room::ActorConfig config;
    config.movementBurst = 7;
    room::RoomActor movementActor(
        room::RoomId{stream.roomId},
        stream.incarnation,
        config
    );
    auto stepMovement = [&](std::vector<room::Input> inputs)
    {
        auto result = movementActor.step(roster, std::move(inputs));
        wire::RoomSnapshot state;
        encodeSnapshot(result.snapshot, config.positionLimit, state);
        return state;
    };

    RoomSnapshotReplica client;
    client.bind(stream);
    auto initial = server.update(
        stream,
        stepMovement({}),
        client.request()
    );
    ASSERT_TRUE(initial && initial->has_full());
    const auto& full = initial->full();
    EXPECT_EQ(full.checksum_version(), 2U);
    EXPECT_EQ(full.movement_burst(), 7U);
    ASSERT_EQ(client.apply(*initial), RoomSnapshotApply::Applied);
    const auto after = stepMovement({{roster.front(), 1, 1, 0}});
    auto update = server.update(stream, after, client.request());
    ASSERT_TRUE(update && update->has_delta());
    ASSERT_EQ(client.apply(*update), RoomSnapshotApply::Applied);
    ASSERT_TRUE(client.state());
    EXPECT_EQ(
        client.state()->SerializeAsString(),
        after.SerializeAsString()
    );
}

TEST_F(
    RoomSnapshotSyncTest, DashSpendIsCheckedAcrossFullAndDeltaUpdates
)
{
    room::ActorConfig config;
    config.movementBurst = 7;
    config.dashEnabled = true;
    room::RoomActor match(
        room::RoomId{stream.roomId},
        stream.incarnation,
        config
    );
    const auto encode = [&](const room::Snapshot& snapshot)
    {
        wire::RoomSnapshot message;
        encodeSnapshot(snapshot, config.positionLimit, message);
        return message;
    };
    RoomSnapshotReplica client;
    client.bind(stream);
    const auto start = server.update(
        stream,
        encode(match.step(roster, {}).snapshot),
        client.request()
    );
    ASSERT_TRUE(start && start->has_full());
    ASSERT_TRUE(start->full().dash_enabled());
    EXPECT_EQ(start->full().checksum_version(), 3U);
    ASSERT_EQ(client.apply(*start), RoomSnapshotApply::Applied);

    const auto cast = match.step(
        roster,
        {{roster.front(), 1, 1, 0, true}}
    );
    ASSERT_EQ(cast.results.front(), room::InputStatus::Applied);
    const auto state = encode(cast.snapshot);
    const auto update = server
                            .update(stream, state, client.request());
    ASSERT_TRUE(update && update->has_delta());
    RoomSnapshotReplica damaged;
    damaged.bind(stream);
    ASSERT_EQ(damaged.apply(*start), RoomSnapshotApply::Applied);
    auto tampered = *update;
    tampered.mutable_delta()
        ->mutable_upsert_players(0)
        ->set_dash_uses(0);
    EXPECT_EQ(damaged.apply(tampered), RoomSnapshotApply::NeedsFull);
    EXPECT_FALSE(damaged.request().has_ack());
    EXPECT_EQ(damaged.state()->checksum(), start->full().checksum());
    ASSERT_EQ(client.apply(*update), RoomSnapshotApply::Applied);
    EXPECT_EQ(
        client.state()->SerializeAsString(),
        state.SerializeAsString()
    );
}

TEST_F(RoomSnapshotSyncTest, AoiProjectsMovementAndFencesOldViews)
{
    roster.erase(roster.begin() + 3, roster.end());
    const auto observer = roster[0].playerId.value();
    const auto other = roster[1].playerId.value();
    const auto distant = roster[2];
    wire::RoomAoiRequest request;
    request.set_radius(1);

    const auto query = [&](const wire::RoomSnapshot& snapshot)
    { return server.updateAoi(stream, snapshot, observer, request); };
    auto frame = step({{distant, 1, 1, 0}, {distant, 2, 1, 0}});
    auto current = query(frame);
    ASSERT_TRUE(current && current->has_full());
    ASSERT_EQ(current->full().entities_size(), 1);
    EXPECT_EQ(current->full().entities(0).player_id(), other);
    EXPECT_EQ(
        current->full().entities(0).membership_epoch(),
        roster[1].epoch
    );

    *request.mutable_ack() = current->target();
    current = query(step({{roster[1], 1, 1, 0}}));
    ASSERT_TRUE(current && current->has_delta());
    ASSERT_EQ(current->delta().changes_size(), 1);
    EXPECT_EQ(
        current->delta().changes(0).kind(),
        wire::ROOM_AOI_MOVE
    );
    EXPECT_EQ(current->delta().changes(0).entity().x(), 1);
    EXPECT_EQ(
        current->delta().baseline().SerializeAsString(),
        request.ack().SerializeAsString()
    );

    *request.mutable_ack() = current->target();
    current = query(step({{roster[1], 2, 1, 0}}));
    ASSERT_TRUE(current && current->has_delta());
    ASSERT_EQ(current->delta().changes_size(), 1);
    EXPECT_EQ(
        current->delta().changes(0).kind(),
        wire::ROOM_AOI_LEAVE
    );
    EXPECT_EQ(
        current->delta().changes(0).entity().player_id(),
        other
    );
    EXPECT_EQ(current->delta().changes(0).entity().x(), 0);

    *request.mutable_ack() = current->target();
    current = query(step({{roster[1], 3, -1, 0}}));
    ASSERT_TRUE(current && current->has_delta());
    ASSERT_EQ(current->delta().changes_size(), 1);
    EXPECT_EQ(
        current->delta().changes(0).kind(),
        wire::ROOM_AOI_ENTER
    );

    *request.mutable_ack() = current->target();
    ++roster[1].epoch;
    frame = step();
    current = query(frame);
    ASSERT_TRUE(current && current->has_delta());
    ASSERT_EQ(current->delta().changes_size(), 2);
    EXPECT_EQ(
        current->delta().changes(0).kind(),
        wire::ROOM_AOI_LEAVE
    );
    EXPECT_EQ(
        current->delta().changes(1).kind(),
        wire::ROOM_AOI_ENTER
    );
    EXPECT_LT(
        current->delta().changes(0).entity().membership_epoch(),
        current->delta().changes(1).entity().membership_epoch()
    );

    auto reconnected = stream;
    ++reconnected.sessionEpoch;
    auto refreshed = server.updateAoi(
        reconnected,
        frame,
        observer,
        request
    );
    ASSERT_TRUE(refreshed && refreshed->has_full());
    EXPECT_EQ(
        refreshed->target().snapshot().session_epoch(),
        reconnected.sessionEpoch
    );
    request.set_radius(2);
    refreshed = query(frame);
    ASSERT_TRUE(refreshed && refreshed->has_full());
    EXPECT_EQ(refreshed->full().entities_size(), 2);
    EXPECT_FALSE(server.updateAoi(stream, frame, 99, request));
    request.set_radius(RoomSnapshotSync::maxAoiRadius + 1);
    EXPECT_FALSE(query(frame));
}

TEST_F(RoomSnapshotSyncTest, ReconnectAndEvictionFallBackToFull)
{
    RoomSnapshotReplica client;
    client.bind(stream);
    const auto first = server
                           .update(stream, step(), client.request());
    ASSERT_TRUE(first);
    ASSERT_EQ(client.apply(*first), RoomSnapshotApply::Applied);
    const auto ack = client.request();
    auto replacement = stream;
    ++replacement.sessionEpoch;
    client.bind(replacement);
    EXPECT_EQ(client.apply(*first), RoomSnapshotApply::Ignored);
    const auto resync = server.update(replacement, step(), ack);
    ASSERT_TRUE(resync);
    EXPECT_TRUE(resync->has_full());

    for (std::size_t index = 0;
         index < RoomSnapshotSync::historyEntries;
         ++index)
        ASSERT_TRUE(server.update(stream, step(), {}));
    const auto afterEviction = server.update(stream, step(), ack);
    ASSERT_TRUE(afterEviction);
    EXPECT_TRUE(afterEviction->has_full());
}

TEST_F(
    RoomSnapshotSyncTest, AThousandClientsApplyTheSameCommittedTick
)
{
    std::vector<RoomSnapshotReplica> clients(1000);
    const auto initial = step();
    for (std::size_t index = 0; index < clients.size(); ++index)
    {
        RoomSnapshotStream recipient = stream;
        recipient.sessionEpoch += index;
        clients[index].bind(recipient);
        const auto update = server.update(
            recipient,
            initial,
            clients[index].request()
        );
        ASSERT_TRUE(update);
        ASSERT_TRUE(update->has_full());
        EXPECT_EQ(
            clients[index].apply(*update),
            RoomSnapshotApply::Applied
        );
    }

    const auto latest = step({{roster.front(), 1, 0, 1}});
    for (std::size_t index = 0; index < clients.size(); ++index)
    {
        RoomSnapshotStream recipient = stream;
        recipient.sessionEpoch += index;
        const auto update = server.update(
            recipient,
            latest,
            clients[index].request()
        );
        ASSERT_TRUE(update);
        ASSERT_TRUE(update->has_delta());
        wire::RoomSnapshotUpdate decoded;
        ASSERT_TRUE(decoded.ParseFromString(update->SerializeAsString(
        )));
        EXPECT_EQ(
            clients[index].apply(decoded),
            RoomSnapshotApply::Applied
        );
        EXPECT_EQ(
            clients[index].state()->checksum(),
            latest.checksum()
        );
    }
}

TEST_F(
    RoomSnapshotSyncTest,
    ByteBudgetAndChecksumGateLeaveReplicaUnchanged
)
{
    RoomSnapshotReplica client;
    client.bind(stream);
    auto state = step();
    const auto good = server.update(stream, state, {});
    ASSERT_TRUE(good);
    ASSERT_EQ(client.apply(*good), RoomSnapshotApply::Applied);
    const auto hash = client.state()->checksum();
    auto damaged = server.update(stream, step(), {});
    ASSERT_TRUE(damaged);
    damaged->mutable_full()->mutable_players(0)->set_x(7);
    EXPECT_EQ(client.apply(*damaged), RoomSnapshotApply::NeedsFull);
    EXPECT_EQ(client.state()->checksum(), hash);

    state.GetReflection()
        ->MutableUnknownFields(&state)
        ->AddLengthDelimited(
            40,
            std::string(RoomSnapshotSync::maxBytes, 'a')
        );
    EXPECT_FALSE(server.update(stream, std::move(state), {}));
}
} // namespace

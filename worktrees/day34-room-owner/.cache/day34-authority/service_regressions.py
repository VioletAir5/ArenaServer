from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/tests/lobby/LobbyServiceTest.cpp')
s=p.read_text()
s=s.replace('''arena::lobby_meta::Metadata durableMetadata(Harness& fixture)
{''','''struct DurableRooms
{
    CoreCheckpoint core;
    std::map<RoomIdentity, service::room::RuntimeImage> images;
    std::map<RoomIdentity, RoomRouteLifecycle> lifecycle;
};
arena::lobby_meta::Metadata durableMetadata(Harness& fixture, DurableRooms* rooms = nullptr)
{''',1)
anchor='''        const auto archives = assembleReplayArchives(*snapshot);'''
insert='''        if (rooms)
        {
            if (!core) throw std::runtime_error("missing durable core");
            rooms->core = *core;
            RoomMigration migration(fixture.config.authority.directoryLimits, fixture.config.authority.bootId);
            const auto directory = migration.load(reader);
            if (!directory) throw std::runtime_error("invalid durable directory");
            for (const auto id : (*directory)->ids())
            {
                const auto* route = (*directory)->find(id);
                auto image = service::room::wire::decodeImage(route->image.checkpoint);
                if (!image) throw std::runtime_error("invalid durable room image");
                rooms->images.emplace(id, std::move(*image));
                rooms->lifecycle.emplace(id, route->lifecycle);
            }
        }
'''
assert anchor in s
s=s.replace(anchor,insert+anchor,1)
anchor='''TEST(
    LobbyServiceTest,
    PasswordReceiptSurvivesRestartAndCannotStealANewerPasswordSession
)'''
assert anchor in s
new='''TEST(LobbyServiceTest, RejectedManualRoomJoinsCannotAllocateDurableOrWorkerState)
{
    Harness h;
    const auto match = h.match();
    DurableRooms beforeRooms;
    const auto before = durableMetadata(h, &beforeRooms);
    h.start();
    const auto activeWorkers = [&]
    { return h.workers[0]->stats().activeRoutes + h.workers[1]->stats().activeRoutes; };
    const auto activeBefore = activeWorkers();
    auto reserved = h.request(1, &match.alice);
    reserved.mutable_message()->mutable_room_join_request()->set_room_id((std::uint64_t{1} << 63) | 7);
    businessError(h.execute(reserved), wire::ERR_BUSINESS_FAILURE);
    auto impossible = h.request(1, &match.alice);
    impossible.mutable_message()->mutable_room_join_request()->set_room_id(93);
    businessError(h.execute(impossible), wire::ERR_BUSINESS_FAILURE);
    h.pump(100ms);
    EXPECT_EQ(activeWorkers(), activeBefore);
    DurableRooms afterRooms;
    const auto after = durableMetadata(h, &afterRooms);
    EXPECT_EQ(after.incarnation_high_water(), before.incarnation_high_water());
    EXPECT_EQ(after.pending_rooms_size(), before.pending_rooms_size());
    EXPECT_EQ(afterRooms.images.size(), beforeRooms.images.size());
    for (const auto& [id, image] : afterRooms.images)
    {
        (void)image;
        EXPECT_NE(id.room, 93u);
    }
}

TEST(LobbyServiceTest, LiveWorkerMetricsMoveToRetiredLedgerWithoutDropsOrDuplicates)
{
    {
        Harness h;
        const auto alice = h.login("alice", 1, "live-metric-manual-001");
        h.joinRoom(1, alice, 94);
        auto query = h.request(1, &alice);
        query.mutable_message()->mutable_room_snapshot_request();
        const auto snapshot = h.execute(query);
        ASSERT_TRUE(snapshot); ASSERT_TRUE(snapshot->message().has_room_snapshot_response());
        const auto actor = snapshot->message().room_snapshot_response().state();
        EXPECT_EQ(h.service->stats().roomActors, 1u);
        EXPECT_GE(h.service->stats().roomTicks, actor.tick());
        auto leave = h.request(1, &alice);
        leave.mutable_message()->mutable_room_leave_request();
        const auto left = h.execute(leave);
        ASSERT_TRUE(left); ASSERT_TRUE(left->message().has_room_leave_response());
        ASSERT_TRUE(h.until([&]
        { return h.workers[0]->stats().activeRoutes + h.workers[1]->stats().activeRoutes == 0; }));
        const auto retired = h.service->stats();
        DurableRooms facts;
        durableMetadata(h, &facts);
        const RoomIdentity id{94, actor.incarnation()};
        ASSERT_EQ(facts.lifecycle.at(id), RoomRouteLifecycle::Retired);
        EXPECT_EQ(retired.roomActors, 0u);
        EXPECT_EQ(retired.roomTicks, facts.images.at(id).counters.ticks);
        EXPECT_EQ(facts.core.rooms.unattributedCounters.ticks, facts.images.at(id).counters.ticks);
        h.start();
        h.pump(100ms);
        EXPECT_EQ(h.service->stats().roomTicks, retired.roomTicks);
        EXPECT_EQ(h.service->stats().roomActors, 0u);
    }
    {
        Harness h(false);
        h.config.authority.rooms.battleDurationTicks = 1;
        h.config.authority.rooms.resultRetention = 500ms;
        h.start();
        const auto match = h.match(); h.ready(match);
        std::optional<wire::RoomStatus> finished;
        ASSERT_TRUE(h.until([&]
        {
            const auto status = h.roomStatus(1, match.alice);
            if (status && status->message().has_room_status_response() &&
                status->message().room_status_response().state().phase() == wire::ROOM_PHASE_FINISHED)
                finished = status->message().room_status_response().state();
            return finished.has_value();
        }));
        EXPECT_EQ(h.service->stats().roomActors, 1u);
        EXPECT_EQ(h.service->stats().settlementsCommitted, 1u);
        EXPECT_GE(h.service->stats().roomTicks, finished->snapshot().tick());
        ASSERT_TRUE(h.until([&]
        { return h.workers[0]->stats().activeRoutes + h.workers[1]->stats().activeRoutes == 0; }));
        EXPECT_EQ(h.service->stats().roomActors, 0u);
        EXPECT_EQ(h.service->stats().settlementsCommitted, 1u);
        h.restart();
        EXPECT_EQ(h.service->stats().settlementsCommitted, 1u);
    }
    {
        Harness h(false);
        h.config.settlementMaxAttempts = 1;
        h.dependencies.saveError = rpc::INTERNAL;
        h.start();
        const auto match = h.match(); h.ready(match);
        ASSERT_TRUE(h.until([&] { return h.dependencies.saveCalls == 1; }));
        h.pump(150ms);
        const auto metadata = durableMetadata(h);
        ASSERT_EQ(metadata.settlements_size(), 1);
        ASSERT_EQ(metadata.settlements(0).phase(), arena::lobby_meta::SettlementDelivery::BLOCKED);
        h.start();
        EXPECT_TRUE(h.until([&] { return h.service->stats().settlementsBlocked == 1; }));
        EXPECT_EQ(h.service->stats().roomActors, 1u);
        EXPECT_GT(h.service->stats().roomTicks, 0u);
        EXPECT_EQ(h.service->stats().settlementsCommitted, 0u);
        h.restart();
        EXPECT_EQ(h.service->stats().settlementsBlocked, 1u);
    }
}

'''
s=s.replace(anchor,new+anchor,1)
p.write_text(s)
print('Added two real worker regressions for manual prevalidation and live-to-retired metrics')
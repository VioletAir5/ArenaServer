from pathlib import Path

def insert_before(file, anchor, test):
    p=Path(file)
    s=p.read_text()
    assert s.count(anchor)==1
    p.write_text(s.replace(anchor,test+anchor))

insert_before('tests/room/RoomActorTest.cpp',
    'TEST(RoomActorTest, InvalidControlsAndForeignMembersCannotMoveAPlayer)',
    '''TEST(RoomActorTest, DashSpendsOnceAndUsesAuthoritativeTicksAfterRestore)
{
    ActorConfig config;
    config.movementBurst = 7;
    config.dashEnabled = true;
    RoomActor actor(RoomId{9}, 1, config);
    const auto player = member(1);
    auto intent = [&](std::uint64_t seq) { return Input{player, seq, 1, 0, true}; };
    auto initial = actor.step({player}, {intent(1)});
    EXPECT_EQ(initial.results[0], InputStatus::MovementLimit);
    EXPECT_EQ(initial.snapshot.players[0].dashUses, 0U);

    auto first = actor.step({player}, {intent(1), intent(1)});
    EXPECT_EQ(first.results, (std::vector{InputStatus::Applied, InputStatus::Duplicate}));
    EXPECT_EQ(first.snapshot.players[0].x, 2);
    EXPECT_EQ(first.snapshot.players[0].dashUses, 1U);
    EXPECT_EQ(first.snapshot.players[0].lastDashTick, first.snapshot.tick);
    EXPECT_EQ(actor.step({player}, {{player, 1, 1, 0}}).results[0], InputStatus::Conflict);
    auto cooling = actor.step({player}, {intent(2)});
    EXPECT_EQ(cooling.results[0], InputStatus::DashCooldown);
    EXPECT_EQ(cooling.snapshot.players[0], first.snapshot.players[0]);

    auto ready = first.snapshot.tick + ActorConfig::dashCooldownTicks;
    while (actor.snapshot().tick + 2 < ready)
        actor.step({player}, {});
    EXPECT_EQ(actor.step({player}, {intent(2)}).results[0], InputStatus::DashCooldown);
    auto recovered = RoomActor::restore(actor.snapshot(), config);
    ASSERT_TRUE(recovered);
    auto second = actor.step({player}, {intent(2)});
    EXPECT_EQ(second.results[0], InputStatus::Applied);
    EXPECT_EQ(second.snapshot.tick, ready);
    EXPECT_EQ((*recovered)->step({player}, {intent(2)}).snapshot, second.snapshot);
    EXPECT_EQ(second.snapshot.players[0].dashUses, 2U);

    ready = second.snapshot.tick + ActorConfig::dashCooldownTicks;
    while (actor.snapshot().tick + 1 < ready)
        actor.step({player}, {});
    const auto third = actor.step({player}, {intent(3)});
    EXPECT_EQ(third.results[0], InputStatus::Applied);
    EXPECT_EQ(third.snapshot.players[0].x, 6);
    EXPECT_EQ(third.snapshot.players[0].dashUses, ActorConfig::dashCapacity);
    const auto denied = actor.step({player}, {intent(4)});
    EXPECT_EQ(denied.results[0], InputStatus::DashDepleted);
    EXPECT_EQ(denied.snapshot.players[0], third.snapshot.players[0]);
    const auto ordinary = actor.step({player}, {{player, 4, -1, 0}});
    EXPECT_EQ(ordinary.results[0], InputStatus::Applied);
    EXPECT_EQ(ordinary.snapshot.players[0].dashUses, ActorConfig::dashCapacity);

    const auto replay = RoomActor::replay(actor.replayLog());
    ASSERT_TRUE(replay);
    EXPECT_EQ(replay->snapshot, ordinary.snapshot);
    auto impossible = ordinary.snapshot;
    ++impossible.players[0].dashUses;
    EXPECT_FALSE(RoomActor::restore(impossible, config));
}

''')
insert_before('tests/room/ReplayFileTest.cpp',
    '''TEST_F(
    ReplayFileTest,
    VersionOneEncodingMatchesExplicitLittleEndianGolden
)''',
    '''TEST_F(ReplayFileTest, DashVersionRetainsIntentAndSpendAcrossCheckpoint)
{
    ActorConfig config;
    config.movementBurst = 7;
    config.dashEnabled = true;
    config.historyTicks = 2;
    RoomActor actor(RoomId{7}, 9, config);
    const Member player{PlayerId{1}, SessionId{11}, 1};
    actor.step({player}, {});
    ASSERT_EQ(actor.step({player}, {{player, 1, 1, 0, true}}).results[0], InputStatus::Applied);
    actor.step({player}, {});
    const auto committed = actor.step({player}, {{player, 2, 1, 0, true}});
    ASSERT_EQ(committed.results[0], InputStatus::DashCooldown);
    const auto log = actor.replayLog();
    ASSERT_TRUE(writeReplayFile(path(), log));
    const auto loaded = readReplayFile(path());
    ASSERT_TRUE(loaded);
    EXPECT_EQ(loaded->config, config);
    EXPECT_EQ(loaded->checkpoint, log.checkpoint);
    ASSERT_EQ(loaded->ticks.size(), 2U);
    ASSERT_EQ(loaded->ticks.back().inputs.size(), 1U);
    EXPECT_TRUE(loaded->ticks.back().inputs.front().dash);
    const auto replay = RoomActor::replay(*loaded);
    ASSERT_TRUE(replay);
    EXPECT_EQ(replay->snapshot, committed.snapshot);
}

''')
insert_before('tests/lobby/RoomSnapshotSyncTest.cpp',
    'TEST_F(RoomSnapshotSyncTest, ReconnectAndEvictionFallBackToFull)',
    '''TEST_F(RoomSnapshotSyncTest, DashSpendIsCheckedAcrossFullAndDeltaUpdates)
{
    room::ActorConfig config;
    config.movementBurst = 7;
    config.dashEnabled = true;
    room::RoomActor match(room::RoomId{stream.roomId}, stream.incarnation, config);
    const auto encode = [&](const room::Snapshot& snapshot)
    {
        wire::RoomSnapshot message;
        encodeSnapshot(snapshot, config.positionLimit, message);
        return message;
    };
    RoomSnapshotReplica client;
    client.bind(stream);
    const auto start = server.update(stream, encode(match.step(roster, {}).snapshot), client.request());
    ASSERT_TRUE(start && start->has_full());
    ASSERT_TRUE(start->full().dash_enabled());
    EXPECT_EQ(start->full().checksum_version(), 3U);
    ASSERT_EQ(client.apply(*start), RoomSnapshotApply::Applied);

    const auto cast = match.step(roster, {{roster.front(), 1, 1, 0, true}});
    ASSERT_EQ(cast.results.front(), room::InputStatus::Applied);
    const auto state = encode(cast.snapshot);
    const auto update = server.update(stream, state, client.request());
    ASSERT_TRUE(update && update->has_delta());
    const auto previous = client.request();
    auto tampered = *update;
    tampered.mutable_delta()->mutable_upsert_players(0)->set_dash_uses(0);
    EXPECT_NE(client.apply(tampered), RoomSnapshotApply::Applied);
    EXPECT_EQ(client.request().SerializeAsString(), previous.SerializeAsString());
    ASSERT_EQ(client.apply(*update), RoomSnapshotApply::Applied);
    EXPECT_EQ(client.state()->SerializeAsString(), state.SerializeAsString());
}

''')

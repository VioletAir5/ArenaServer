exec(open('.cache/normal-check/day56-movement-core-edit.py').read().split("\nedit('services/room/include")[0])

p = Path('tests/room/RoomActorTest.cpp')
t = p.read_text()
needle = 'TEST(RoomActorTest, InvalidControlsAndForeignMembersCannotMoveAPlayer)'
test = '''TEST(RoomActorTest, MovementCreditBoundsCatchUpAndSurvivesRestore)
{
    ActorConfig config;
    config.movementBurst = 7;
    config.historyTicks = 4;
    RoomActor actor(RoomId{9}, 1, config);
    const auto a = member(1);
    const auto b = member(2);
    for (unsigned tick = 0; tick < 12; ++tick)
        actor.step({a, b}, {});

    std::vector<Input> attempts;
    for (std::uint64_t sequence = 8; sequence; --sequence)
        attempts.push_back({a, sequence, 1, 0});
    attempts.push_back({b, 1, -1, 0});
    const auto burst = actor.step({a, b}, std::move(attempts));
    ASSERT_EQ(burst.results.size(), 9U);
    EXPECT_EQ(burst.results.front(), InputStatus::MovementLimit);
    EXPECT_TRUE(std::all_of(
        burst.results.begin() + 1, burst.results.end(),
        [](auto status) { return status == InputStatus::Applied; }
    ));
    EXPECT_EQ(burst.snapshot.players[0].x, 7);
    EXPECT_EQ(burst.snapshot.players[0].sequence, 7U);
    EXPECT_EQ(burst.snapshot.players[0].movementCredits, 0U);
    EXPECT_EQ(burst.snapshot.players[1].movementCredits, 6U);
    EXPECT_EQ(burst.snapshot.movementBurst, 7U);

    auto restored = RoomActor::restore(burst.snapshot, config);
    ASSERT_TRUE(restored);
    const std::vector<Input> next{
        {a, 7, 1, 0}, {a, 8, 1, 0}, {a, 9, 0, 0}, {a, 10, 1, 0}};
    const auto applied = actor.step({a, b}, next);
    const auto resumed = (*restored)->step({a, b}, next);
    EXPECT_EQ(applied.results, (std::vector{
        InputStatus::Duplicate, InputStatus::Applied,
        InputStatus::Applied, InputStatus::MovementLimit}));
    EXPECT_EQ(resumed.results, applied.results);
    EXPECT_EQ(resumed.snapshot, applied.snapshot);
    EXPECT_EQ(applied.snapshot.players[0].x, 8);
    EXPECT_EQ(applied.snapshot.players[0].sequence, 9U);

    const auto replay = RoomActor::replay(actor.replayLog());
    ASSERT_TRUE(replay);
    EXPECT_EQ(replay->snapshot, applied.snapshot);

    const auto replacement = member(1, 2);
    const auto joined = actor.step(
        {replacement, b}, {{replacement, 1, 1, 0}, {replacement, 2, 1, 0}}
    );
    EXPECT_EQ(joined.results, (std::vector{
        InputStatus::Applied, InputStatus::MovementLimit}));
    EXPECT_EQ(joined.snapshot.players[0].x, 1);
}

'''
assert t.count(needle) == 1
p.write_text(t.replace(needle, test + needle))

p = Path('tests/room/ReplayFileTest.cpp')
t = p.read_text()
needle = '''TEST_F(
    ReplayFileTest,
    VersionOneEncodingMatchesExplicitLittleEndianGolden
)'''
test = '''TEST_F(ReplayFileTest, MovementVersionRetainsCreditInRollingCheckpoint)
{
    ActorConfig config;
    config.historyTicks = 2;
    config.movementBurst = 7;
    RoomActor actor(RoomId{7}, 9, config);
    const Member player{PlayerId{1}, SessionId{11}, 1};
    for (unsigned tick = 0; tick < 10; ++tick)
        actor.step({player}, {});
    actor.step({player}, {{player, 1, 1, 0}, {player, 2, 1, 0}});
    actor.step({player}, {});
    auto accepted = actor.step({player}, {{player, 3, 1, 0}});
    const auto original = actor.replayLog();
    ASSERT_EQ(original.checkpoint.players.size(), 1U);
    ASSERT_EQ(original.checkpoint.players[0].movementCredits, 5U);

    ASSERT_TRUE(writeReplayFile(path(), original));
    const auto loaded = readReplayFile(path());
    ASSERT_TRUE(loaded);
    EXPECT_EQ(loaded->config, config);
    EXPECT_EQ(loaded->checkpoint, original.checkpoint);
    const auto replayed = RoomActor::replay(*loaded);
    ASSERT_TRUE(replayed);
    EXPECT_EQ(replayed->snapshot, accepted.snapshot);
}

'''
assert t.count(needle) == 1
p.write_text(t.replace(needle, test + needle))

p = Path('tests/lobby/RoomSnapshotSyncTest.cpp')
t = p.read_text()
needle = 'TEST_F(RoomSnapshotSyncTest, ReconnectAndEvictionFallBackToFull)'
test = '''TEST_F(RoomSnapshotSyncTest, MovementCreditSurvivesFullAndDeltaUpdates)
{
    room::ActorConfig config;
    config.movementBurst = 7;
    room::RoomActor movementActor(room::RoomId{stream.roomId}, stream.incarnation, config);
    auto stepMovement = [&](std::vector<room::Input> inputs)
    {
        auto result = movementActor.step(roster, std::move(inputs));
        wire::RoomSnapshot state;
        encodeSnapshot(result.snapshot, config.positionLimit, state);
        return state;
    };

    RoomSnapshotReplica client;
    client.bind(stream);
    auto initial = server.update(stream, stepMovement({}), client.request());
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
    EXPECT_EQ(client.state()->SerializeAsString(), after.SerializeAsString());
}

'''
assert t.count(needle) == 1
p.write_text(t.replace(needle, test + needle))

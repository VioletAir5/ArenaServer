from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/src/LobbyAuthority.cpp'
s=p.read_text()
old='''                jobs.reserve(roomJobs.size());
                jobs.assign(roomJobs.begin(), roomJobs.end());
                roomJobs.clear();'''
new='''                const auto batchLimit = std::max<std::size_t>(1,
                    std::min(config.maxRoomPending, config.directoryLimits.maxCommands / 2));
                const auto count = std::min(roomJobs.size(), batchLimit);
                jobs.reserve(count);
                const auto end = roomJobs.begin() + static_cast<std::ptrdiff_t>(count);
                jobs.assign(roomJobs.begin(), end);
                roomJobs.erase(roomJobs.begin(), end);'''
assert old in s
s=s.replace(old,new,1)
p.write_text(s)
p=root/'tests/lobby/LobbyAuthorityTest.cpp'
s=p.read_text().replace('#include "lobby/ReplayArchive.h"','#include "lobby/ReplayArchive.h"\n#include "lobby/LegacyRoomImport.h"\n#include "lobby_state.pb.h"')
anchor='''TEST_F(
    LobbyAuthorityTest,
    LeaseAndReceiptExpiryAreExclusiveAndGraceIsNotResetByReopen
)'''
assert anchor in s
new='''TEST_F(LobbyAuthorityTest, PureValueCutoffsAreBoundedFairAndDoNotDuplicatePendingTicks)
{
    config.directoryLimits.maxCommands = 2;
    open();
    const std::array ids{manual(55), manual(56), manual(57)};
    const auto tick = [&]
    {
        const auto revision = authority->snapshot()->revision;
        milliseconds += 50;
        authority->requestTick();
        ASSERT_TRUE(until([&] { return authority->snapshot()->revision > revision; }));
    };
    tick();
    std::size_t admitted = 0;
    for (const auto id : ids)
        admitted += !authority->snapshot()->directory->find(id)->inbox.empty();
    EXPECT_EQ(admitted, 2u);
    tick();
    for (const auto id : ids)
    {
        const auto* route = authority->snapshot()->directory->find(id);
        ASSERT_EQ(route->inbox.size(), 1u);
        EXPECT_EQ(route->inbox[0].operation.kind, RoomIngressKind::Tick);
        EXPECT_EQ(route->inbox[0].operation.tick, 1u);
        EXPECT_EQ(authority->snapshot()->roomImages.at(id)->logicalCutoff, 0u);
        EXPECT_EQ(authority->snapshot()->roomImages.at(id)->actor.tick, 0u);
    }
    tick();
    for (const auto id : ids)
        EXPECT_EQ(authority->snapshot()->directory->find(id)->inbox.size(), 1u);
}

TEST_F(LobbyAuthorityTest, CutoffSamplesCurrentAuthorizationAfterMembershipChanges)
{
    open(); login(7, 55);
    const auto id = manual();
    auto command = workerCommand(id, service::room::RuntimeCommandKind::Snapshot, 7);
    const auto encoded = service::room::wire::encodeCommand(command);
    ASSERT_TRUE(encoded);
    const auto current = binding(7);
    call([id, current, bytes = *encoded](auto& work, auto capture)
    {
        work.roomChanges.push_back(RoomAccept{id, 1, {"query", RoomIngressKind::Input, 0, bytes}});
        if (!work.online->leaveRoom(current)) throw std::runtime_error("leave failed");
        capture(pong());
    }, true);
    const auto snapshot = authority->snapshot();
    const auto* route = snapshot->directory->find(id);
    ASSERT_EQ(route->inbox.size(), 2u);
    EXPECT_EQ(route->inbox.back().operation.kind, RoomIngressKind::Tick);
    auto cutoff = service::room::wire::decodeCutoff(route->inbox.back().operation.payload);
    ASSERT_TRUE(cutoff);
    EXPECT_TRUE(cutoff->roster.empty());
    ASSERT_EQ(cutoff->currentAuthorizations.size(), 1u);
    EXPECT_EQ(cutoff->currentAuthorizations[0].member.playerId, PlayerId{7});
    EXPECT_EQ(cutoff->currentAuthorizations[0].connectionHandle, current.connectionId);
    cutoff->commands.push_back(command);
    const auto proposal = service::room::RoomRuntime::step(*snapshot->roomImages.at(id), *cutoff);
    ASSERT_TRUE(proposal);
    ASSERT_EQ(proposal->results.size(), 1u);
    EXPECT_EQ(proposal->results[0].error, service::room::RuntimeError::BusinessFailure);
    EXPECT_EQ(snapshot->roomImages.at(id)->logicalCutoff, 0u);
}

TEST_F(LobbyAuthorityTest, LegacyV1IsAdoptedAsExactValuesWithoutLobbyKernelExecution)
{
    open(); login(7, 55);
    const auto saved = authority->snapshot();
    const auto current = binding(7);
    auto online = OnlineRegistry::restore(saved->core.registry, config.registry,
        [this] { return wall.load(); }, [](SessionBinding) { return [] {}; });
    ASSERT_TRUE(online);
    auto oldConfig = config.rooms;
    oldConfig.externalTicks = oldConfig.externalSettlement = true;
    oldConfig.incarnationSource = [] { return 1u; };
    oldConfig.now = [this] { return Authority::Clock::time_point{} + std::chrono::milliseconds(milliseconds.load()); };
    oldConfig.wallNow = [this] { return std::chrono::system_clock::time_point{std::chrono::seconds(wall.load())}; };
    RoomService legacy(*online, oldConfig);
    legacy.start({});
    ASSERT_TRUE(legacy.snapshot(current, saved->core.registry.entries.front().snapshot.sessionId,
        RoomId{55}, [](auto) {}));
    ASSERT_TRUE(legacy.advance());
    const auto checkpoint = legacy.checkpoint();
    const auto history = legacy.replayLog(RoomId{55});
    ASSERT_TRUE(checkpoint); ASSERT_TRUE(history);
    const auto imported = splitLegacyRooms(*checkpoint);
    ASSERT_TRUE(imported); ASSERT_EQ(imported->images.size(), 1u);
    // Only this fixture executes the old kernel. The online owner sees the v1 bytes below.
    legacy.stop(); online->reset();
    auto core = saved->core;
    core.rooms = *checkpoint; core.distributedRooms = false;
    auto coreBytes = encodeCoreCheckpoint(core);
    ASSERT_TRUE(coreBytes);
    arena::lobby_state::CoreCheckpoint v1;
    ASSERT_TRUE(v1.ParseFromString(*coreBytes));
    v1.set_version(1); v1.clear_distributed_rooms();
    auto meta = saved->meta;
    meta.set_incarnation_high_water(1);
    auto replay = encodeReplayLog(*history);
    ASSERT_TRUE(replay);
    close();
    {
        AtomicJournal journal(context.get_executor(), config.journal);
        std::optional<AtomicJournal::Result> result;
        ASSERT_TRUE(journal.commit(journal.snapshot()->revision,
            {{"authority/core", v1.SerializeAsString()}, {"authority/meta", meta.SerializeAsString()},
             {"replay/55/1/1", *replay}}, [&](auto value) { result = value; }));
        ASSERT_TRUE(until([&] { return result.has_value(); }));
        ASSERT_TRUE(*result);
        journal.stop(); ASSERT_TRUE(until([&] { return journal.stats().closed; }));
    }
    open();
    ASSERT_EQ(authority->snapshot()->core.rooms.actors.size(), 1u);
    EXPECT_TRUE(authority->snapshot()->roomImages.empty());
    const auto staged = imported->images.front();
    ASSERT_TRUE(service::room::RoomRuntime::validate(staged));
    const RoomIdentity id{55, 1};
    const auto value = workerImage(staged, 0);
    call([id, value](auto& work, auto capture)
    {
        work.roomChanges.push_back(RoomCreate{id, "worker-a", value});
        work.legacyRooms.actors.clear(); work.legacyRooms.matches.clear();
        work.legacyRooms.roomCounters.clear(); capture(pong());
    });
    EXPECT_TRUE(authority->snapshot()->core.distributedRooms);
    EXPECT_TRUE(authority->snapshot()->core.rooms.actors.empty());
    EXPECT_EQ(authority->snapshot()->roomImages.at(id)->actor, staged.actor);
    EXPECT_EQ(authority->snapshot()->roomImages.at(id)->counters, staged.counters);
    close(); open();
    EXPECT_EQ(authority->snapshot()->roomImages.at(id)->actor, staged.actor);
    auto input = workerCommand(id, service::room::RuntimeCommandKind::Input, 7);
    input.sequence = 1; input.dx = 1;
    workerStep(id, {input});
    const auto final = authority->snapshot()->roomImages.at(id)->actor;
    close();
    AtomicJournal journal(context.get_executor(), config.journal);
    const auto archives = assembleReplayArchives(*journal.snapshot(), {}, config.journal.maxKeys);
    ASSERT_TRUE(archives); ASSERT_EQ(archives->size(), 1u);
    EXPECT_EQ(archives->front().finalSnapshot, final);
    EXPECT_EQ(archives->front().log.ticks.size(), 2u);
    journal.stop(); ASSERT_TRUE(until([&] { return journal.stats().closed; }));
}

'''
s=s.replace(anchor,new+anchor,1)
p.write_text(s)
print('Fairness, current authorization, and real v1 adoption regressions added')
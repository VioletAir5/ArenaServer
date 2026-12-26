from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/tests/lobby/LobbyAuthorityTest.cpp')
s=p.read_text()
a=s.index('    arena::storage::SaveResultRequest request;',s.index('ZeroAttemptBlockedSettlement'))
b=s.index('    const auto original = authority->snapshot()->meta.settlements(0);',a)
original=s[a:b]
# Reuse the same canonical terminal-intent fixture in both acknowledgement paths.
method=original.replace('    call([request]', '    call([request]')
method=method.replace('record->set_room_id(id.room);','record->set_room_id(id.room);')
insert='''    void settlementIntent(RoomIdentity id)
    {
        const auto image = authority->snapshot()->roomImages.at(id);
        const auto& match = *image->managed;
'''+method+'''    }
'''
anchor='''    SessionBinding binding(std::uint64_t player)
'''
assert anchor in s
s=s.replace(anchor,insert+anchor,1)
# indexes changed; find the exact duplicated source and keep only a helper call.
a=s.index(original,s.index('ZeroAttemptBlockedSettlement'))
s=s[:a]+'    settlementIntent(id);\n'+s[a+len(original):]
anchor='''TEST_F(
    LobbyAuthorityTest,
    FinalApplyAndRetireMoveKnownCountersExactlyOnce
)'''
assert anchor in s
new='''TEST_F(LobbyAuthorityTest, DurableSettlementAckMayPrecedeWorkerFinishAndSurvivesReopen)
{
    config.rooms.battleDurationTicks = 1;
    open();
    const auto id = match(); ready(id); settlementIntent(id);
    service::room::RuntimeCommand ack;
    ack.kind = service::room::RuntimeCommandKind::SettlementAck;
    ack.matchId = authority->snapshot()->roomImages.at(id)->managed->allocation.matchId;
    ack.committed = true;
    const auto bytes = service::room::wire::encodeCommand(ack);
    ASSERT_TRUE(bytes);
    const auto before = authority->snapshot();
    auto forged = submit([](auto& work, auto capture)
    {
        auto* intent = work.meta.mutable_settlements(0);
        intent->set_attempts(1); intent->set_phase(arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED);
        capture(pong());
    });
    EXPECT_FALSE(await(forged)); EXPECT_EQ(authority->snapshot(), before);
    call([id, payload = *bytes](auto& work, auto capture)
    {
        auto* intent = work.meta.mutable_settlements(0);
        intent->set_attempts(1); intent->set_phase(arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED);
        intent->set_retention_deadline_nanos(work.now.time_since_epoch().count() + 30'000'000'000LL);
        work.roomChanges.push_back(RoomAccept{id, 1, {"ack", RoomIngressKind::Settlement, 0, payload}});
        capture(pong());
    });
    EXPECT_EQ(authority->snapshot()->roomImages.at(id)->managed->phase, service::room::RuntimePhase::Settling);
    close(); open();
    EXPECT_EQ(authority->snapshot()->meta.settlements(0).phase(), arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED);
    call([](auto&, auto capture) { capture(pong()); }, true);
    const auto snapshot = authority->snapshot();
    const auto* route = snapshot->directory->find(id);
    ASSERT_EQ(route->inbox.size(), 2u);
    auto cutoff = service::room::wire::decodeCutoff(route->inbox.back().operation.payload);
    ASSERT_TRUE(cutoff); cutoff->commands.push_back(ack);
    const auto proposal = service::room::RoomRuntime::step(*snapshot->roomImages.at(id), *cutoff);
    ASSERT_TRUE(proposal); ASSERT_TRUE(proposal->releaseMembership);
    ASSERT_FALSE(proposal->replay);
    const auto value = workerImage(proposal->image, route->inbox.back().sequence);
    const std::vector<RoomAppliedReply> replies{{route->inbox[0].sequence, {}}, {route->inbox[1].sequence, {}}};
    call([id, value, replies, match = ack.matchId](auto& work, auto capture)
    {
        work.roomChanges.push_back(RoomApply{id, "worker-a", 1, value, replies, {}});
        if (!work.online->finishMatch(RoomId{id.room}, match)) throw std::runtime_error("finish failed");
        capture(pong());
    });
    EXPECT_EQ(authority->snapshot()->roomImages.at(id)->managed->phase, service::room::RuntimePhase::Finished);
    EXPECT_TRUE(authority->snapshot()->core.registry.rooms.empty());
    close(); open();
    EXPECT_EQ(authority->snapshot()->roomImages.at(id)->managed->phase, service::room::RuntimePhase::Finished);
}

'''
s=s.replace(anchor,new+anchor,1)
p.write_text(s)
print('Added pending trusted ACK recovery and delayed worker release regression')
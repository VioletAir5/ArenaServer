from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/tests/lobby/LobbyAuthorityTest.cpp')
s=p.read_text()
a=s.index('    open();',s.index('PendingRoomReservationCannotRenewOrPublishWithoutItsDurableIdentity'))
b=s.index('\nTEST_F(',a)
old=s[a:b]
new='''    open();
    login(7);
    call([](auto& work, auto capture)
    {
        auto* p = work.meta.add_pending_rooms(); p->set_room_id(55); p->set_incarnation(1);
        p->set_created_unix_ms(1700000000000); p->set_deadline_nanos(10'000'000'000LL);
        work.meta.set_incarnation_high_water(1); capture(pong());
    });
    const auto before = authority->snapshot();
    auto renewed = submit([](auto& work, auto capture)
    { work.meta.mutable_pending_rooms(0)->set_deadline_nanos(11'000'000'000LL); capture(pong()); });
    EXPECT_FALSE(await(renewed)); EXPECT_EQ(authority->snapshot(), before);
    const RoomIdentity id{55, 1};
    const auto created = service::room::RoomRuntime::create(RoomId{55}, 1, workerPolicy());
    ASSERT_TRUE(created);
    const auto value = workerImage(*created, 0);
    call([id, value](auto& work, auto capture)
    {
        work.roomChanges.push_back(RoomCreate{id, "worker-a", value});
        capture(pong());
    });
    call([](auto&, auto capture) { capture(pong()); }, true);
    EXPECT_TRUE(authority->snapshot()->directory->find(id)->inbox.empty());
    EXPECT_EQ(authority->snapshot()->roomImages.at(id)->logicalCutoff, 0u);
    EXPECT_EQ(authority->snapshot()->meta.pending_rooms_size(), 1);
    const auto current = binding(7);
    call([current](auto& work, auto capture)
    {
        if (!work.online->joinRoom(current, RoomId{55})) throw std::runtime_error("final join failed");
        work.meta.clear_pending_rooms(); capture(pong());
    });
    call([](auto&, auto capture) { capture(pong()); }, true);
    ASSERT_EQ(authority->snapshot()->directory->find(id)->inbox.size(), 1u);
    EXPECT_EQ(authority->snapshot()->directory->find(id)->inbox.front().operation.kind, RoomIngressKind::Tick);
    EXPECT_TRUE(authority->snapshot()->meta.pending_rooms().empty());
    EXPECT_TRUE(authority->snapshot()->core.rooms.actors.empty());
}
'''
s=s[:a]+new+s[b:]
p.write_text(s)
print('Extended existing reservation regression to cover manual activation/join fence')
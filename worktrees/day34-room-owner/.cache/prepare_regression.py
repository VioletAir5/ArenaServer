from pathlib import Path
p=Path('tests/lobby/RoomCoordinatorTest.cpp');s=p.read_text();idx=s.rindex('} // namespace')
s=s[:idx]+'''TEST(RoomCoordinator, PrepareUsesOwnerFenceWhileAnAlreadyCalculatedTickCommitsAheadOfIt)
{
    Stack s;
    const auto id=s.manual();
    const auto initial=*s.authority->snapshot()->directory->find(id);
    const bool sourceA=*RoomClient::nodeOf(initial.owner)=="room-a";
    ReplyProxy proxy(s.io,sourceA?s.a->port():s.b->port());
    if(sourceA) s.proxyA=proxy.port(); else s.proxyB=proxy.port();
    s.reload(); proxy.holdNext=true;
    s.elapsed+=50; s.authority->requestTick(); s.coordinator->wake();
    ASSERT_TRUE(s.until([&]{return bool(proxy.held);},300ms));
    arena::rpc::Response frame;
    ASSERT_TRUE(frame.ParseFromString(proxy.held->response));
    ASSERT_EQ(frame.status(),arena::rpc::OK);
    arena::room::ExecuteReply actual;
    ASSERT_TRUE(actual.ParseFromString(frame.payload()));
    const auto before=*s.authority->snapshot()->directory->find(id);
    ASSERT_EQ(before.inbox.size(),1);
    ASSERT_EQ(before.inbox.front().operation.kind,RoomIngressKind::Tick);
    RoomApply apply{id,before.owner,before.ownerEpoch,
        {actual.image().physical_tick(),actual.image().checksum(),actual.image().cursor(),actual.image().opaque(),actual.image().logical_tick()},
        {{before.inbox.front().sequence,{}}},std::nullopt};
    ASSERT_TRUE(actual.has_replay());
    auto tick=rw::decodeTick(actual.replay());
    auto old=rw::decodeImage(before.image.checkpoint);
    ASSERT_TRUE(tick); ASSERT_TRUE(old);
    auto replay=rw::encodeReplayLog({old->policy.actor,old->actor,{*tick}});
    ASSERT_TRUE(replay);
    apply.replay=RoomReplayExtent{tick->tick,tick->tick,std::move(*replay)};
    auto first=std::make_shared<std::optional<std::expected<RoomHandoff,arena::rpc::Status>>>();
    auto duplicate=std::make_shared<std::optional<std::expected<RoomHandoff,arena::rpc::Status>>>();
    bool captured=false;
    s.transact([&](auto& work,auto complete){
        // Keep this Authority mutation active while the other strand captures
        // Prepare. Its write must queue behind this real worker TickApply.
        auto one=s.coordinator->startMigration(id,before.ownerEpoch,1,sourceA?"room-b":"room-a",s.now()+1s,[first](auto result){*first=std::move(result);});
        auto two=s.coordinator->startMigration(id,before.ownerEpoch,1,sourceA?"room-b":"room-a",s.now()+1s,[duplicate](auto result){*duplicate=std::move(result);});
        EXPECT_TRUE(one);EXPECT_TRUE(two);
        const auto deadline=std::chrono::steady_clock::now()+300ms;
        while(!s.coordinator->stats().walInflight && std::chrono::steady_clock::now()<deadline)
            s.io.run_one_for(1ms);
        captured=s.coordinator->stats().walInflight==1;
        // Drain queued coordinator posts, including the identical second start.
        // This strand remains occupied, so neither queued Prepare can mutate yet.
        s.io.poll();
        EXPECT_FALSE(first->has_value()); EXPECT_FALSE(duplicate->has_value());
        work.roomChanges.push_back(apply);
        Stack::capture(complete);
    });
    ASSERT_TRUE(captured);
    EXPECT_GE(s.authority->snapshot()->directory->find(id)->image.logicalTick,actual.image().logical_tick());
    ASSERT_TRUE(s.until([&]{return first->has_value() && duplicate->has_value();},300ms));
    EXPECT_TRUE(**first) << "a forward TickApply is not an owner fence conflict";
    EXPECT_TRUE(**duplicate) << "the same durable Prepare must remain idempotent";
    proxy.release();
    EXPECT_TRUE(s.until([&]{return s.authority->snapshot()->directory->find(id)->ownerEpoch==2;}));
    EXPECT_GE(s.authority->snapshot()->directory->find(id)->image.logicalTick,actual.image().logical_tick());
    s.stopCoordinator();
}
'''+s[idx:];p.write_text(s)
p=Path('.cache/coordinator_build.py');s=p.read_text().replace('lanes-green-build-2','prepare-red-build');s=s.replace(",'ArenaLobby','ArenaRoom','arena_replay','arena_replay_export','arena_room_fsync_fault'",'');p.write_text(s)
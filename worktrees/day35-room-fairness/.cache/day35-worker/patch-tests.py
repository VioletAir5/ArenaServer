from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
p=root/'tests/room/RoomWorkerTest.cpp'
s=p.read_text()
s+='''
TEST(RoomWorker, UnrelatedExecuteDoesNotWaitForControlJournalAck)
{
    Harness h;
    const auto a=h.create(7), b=h.create(8), c=h.create(9);
    ASSERT_EQ(h.call("room.activate",h.activation(b)).status(),arena::rpc::OK);
    ASSERT_EQ(h.call("room.activate",h.activation(c)).status(),arena::rpc::OK);
    holdSync.store(true); syncEntered.store(false); SyncRelease release;
    std::optional<arena::rpc::Response> ar,br,cr;
    auto submit=[&](std::string method,const auto& request,auto& result){
        return h.client->call(h.request(method,unwrap(wire::serializeMessage(request))),{},[&result](auto response){result=std::move(response);});
    };
    auto ac=submit("room.activate",h.activation(a),ar);
    ASSERT_TRUE(ac); ASSERT_TRUE(h.until([]{return syncEntered.load();}));
    auto bc=submit("room.execute",h.execution(b),br);
    auto cc=submit("room.execute",h.execution(c),cr);
    ASSERT_TRUE(bc); ASSERT_TRUE(cc);
    EXPECT_TRUE(h.until([&]{return br&&cr;},100ms));
    EXPECT_FALSE(ar.has_value());
    EXPECT_EQ(h.worker->stats().journalPending,1);
    holdSync.store(false);
    ASSERT_TRUE(h.until([&]{return ar&&br&&cr;}));
    EXPECT_EQ(ar->status(),arena::rpc::OK);
    EXPECT_EQ(br->status(),arena::rpc::OK);
    EXPECT_EQ(cr->status(),arena::rpc::OK);
}
'''
p.write_text(s)
from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/tests/room/RoomWorkerTest.cpp');s=p.read_text();s+='''
TEST(RoomWorker, DestroyWithQueuedAndComputingJobsJoinsRealThreads)
{
    const auto threadCount=[] {
        std::size_t n=0;
        for (const auto& entry:std::filesystem::directory_iterator("/proc/self/task")) {(void)entry;++n;}
        return n;
    };
    const auto threads=threadCount(),fds=descriptors();
    {
        Harness h;
        const auto image=h.create();
        ASSERT_EQ(h.call("room.activate",h.activation(image)).status(),arena::rpc::OK);
        slowRoom.store(7);cpuEntered.store(false);
        struct Reset{~Reset(){slowRoom.store(0);}}reset;
        std::optional<arena::rpc::Response> first,second;
        auto one=h.client->call(h.request("room.execute",unwrap(wire::serializeMessage(h.execution(image)))),{},[&](auto r){first=std::move(r);});
        ASSERT_TRUE(one);ASSERT_TRUE(h.until([]{return cpuEntered.load();},100ms));
        auto two=h.client->call(h.request("room.execute",unwrap(wire::serializeMessage(h.execution(image)))),{},[&](auto r){second=std::move(r);});
        ASSERT_TRUE(two);
        ASSERT_TRUE(h.until([&]{return h.worker->stats().activeJobs==2;},100ms));
        h.worker.reset();
        EXPECT_GT(threadCount(),threads);
        ASSERT_TRUE(h.until([&]{return first&&second&&threadCount()==threads;},2s));
        EXPECT_NE(first->status(),arena::rpc::OK);
        EXPECT_NE(second->status(),arena::rpc::OK);
    }
    EXPECT_EQ(threadCount(),threads);EXPECT_EQ(descriptors(),fds);
}
''';p.write_text(s)
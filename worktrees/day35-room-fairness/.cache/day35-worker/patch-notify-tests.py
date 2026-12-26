from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=root/'tests/room/RoomWorkerTest.cpp';s=p.read_text();start=s.index('extern "C" void* realWaitAllocation(');end=s.index('extern "C" int __real_fdatasync(int);',start);s=s[:start]+s[end:]
start=s.index('TEST(RoomWorker, TimerSchedulingFailureCannotStrandAcceptedCpuLoan)');end=s.index('TEST(RoomWorker, PoisonedJournalRejectsAlreadyActivatedRoomExecute)',start);s=s[:start]+s[end:]
s=s.replace('size>=128','size>=64')
s+='''
TEST(RoomWorker, CompletionPreparationAndSubmitFailureReleaseExactlyOneLoan)
{
    for (unsigned mode : {2u,3u})
    {
        Harness h;const auto image=h.create();
        ASSERT_EQ(h.call("room.activate",h.activation(image)).status(),arena::rpc::OK);
        failedScheduling.store(0);failScheduling.store(mode);
        struct Reset {~Reset(){failScheduling.store(0);}} reset;
        EXPECT_EQ(h.call("room.execute",h.execution(image)).status(),arena::rpc::OVERLOADED);
        EXPECT_EQ(failedScheduling.load(),1);
        EXPECT_EQ(failScheduling.load(),0);
        EXPECT_EQ(h.worker->stats().activeJobs,0);
        EXPECT_EQ(h.worker->stats().pendingBytes,0);
        EXPECT_EQ(h.worker->stats().pendingOperations,0);
        EXPECT_EQ(h.worker->stats().computing,0);
        EXPECT_EQ(h.call("room.execute",h.execution(image)).status(),arena::rpc::OK);
        h.close();
    }
}
TEST(RoomWorker, JournalPoisonDuringCpuRejectsTheCompletedProposal)
{
    Harness h;const auto image=h.create(8),other=h.create(7);
    ASSERT_EQ(h.call("room.activate",h.activation(image)).status(),arena::rpc::OK);
    slowRoom.store(8);cpuEntered.store(false);
    struct Reset {~Reset(){slowRoom.store(0);}} reset;
    std::optional<arena::rpc::Response> result;
    auto call=h.client->call(h.request("room.execute",unwrap(wire::serializeMessage(h.execution(image)))),{},[&](auto r){result=std::move(r);});
    ASSERT_TRUE(call);ASSERT_TRUE(h.until([]{return cpuEntered.load();},100ms));
    failSync.store(true);
    ASSERT_EQ(h.call("room.stage",h.staging(other)).status(),arena::rpc::OUTCOME_UNKNOWN);
    EXPECT_FALSE(result.has_value());
    ASSERT_TRUE(h.until([&]{return result.has_value();}));
    EXPECT_EQ(result->status(),arena::rpc::UNAVAILABLE);
    EXPECT_EQ(h.worker->stats().activeJobs,0);
}
''';p.write_text(s)
p=root/'tests/room/CMakeLists.txt';s=p.read_text().replace(' -Wl,--wrap=_ZN5boost4asio6detail16thread_info_base8allocateEPS2_m','');p.write_text(s)
p=root/'.cache/day35-worker/run-focused.py';s=p.read_text().replace("link.insert(1,'-Wl,--wrap=_ZN5boost4asio6detail16thread_info_base8allocateEPS2_m')\n",'');p.write_text(s)
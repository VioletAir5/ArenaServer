from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=root/'tests/room/RoomWorkerTest.cpp';s=p.read_text()
s=s.replace('#include <unistd.h>','#include <unistd.h>\n#include <execinfo.h>\n#include <dlfcn.h>\n#include <cstring>')
s=s.replace('std::atomic<std::uint64_t> slowRoom{0};','std::atomic<unsigned> failScheduling{0}, failedScheduling{0};\nstd::atomic<std::uint64_t> slowRoom{0};')
point=s.index('extern "C" int __real_fdatasync(int);')
s=s[:point]+'''extern "C" void* realNew(std::size_t) asm("__real__Znwm");
extern "C" void* wrappedNew(std::size_t) asm("__wrap__Znwm");
extern "C" void* wrappedNew(std::size_t size)
{
    const auto mode=failScheduling.load();
    if(mode)
    {
        void* frames[32];const auto n=::backtrace(frames,32);
        const auto* needle=mode==1?"armComputePoll":mode==2?"prepareCompletion":"ThreadPool6submit";
        for(int i=0;i<n;++i)
        {
            Dl_info info{};
            if(::dladdr(frames[i],&info)&&info.dli_sname&&std::strstr(info.dli_sname,needle))
            {
                if(failScheduling.exchange(0)) {++failedScheduling;throw std::bad_alloc{};}
                break;
            }
        }
    }
    return realNew(size);
}
'''+s[point:]
s+='''
TEST(RoomWorker, TimerSchedulingFailureCannotStrandAcceptedCpuLoan)
{
    Harness h;const auto image=h.create();
    ASSERT_EQ(h.call("room.activate",h.activation(image)).status(),arena::rpc::OK);
    slowRoom.store(7);cpuEntered.store(false);failedScheduling.store(0);
    struct Reset{~Reset(){slowRoom.store(0);failScheduling.store(0);}}reset;
    std::optional<arena::rpc::Response> result;
    auto call=h.client->call(h.request("room.execute",unwrap(wire::serializeMessage(h.execution(image)))),{},[&](auto r){result=std::move(r);});
    ASSERT_TRUE(call);ASSERT_TRUE(h.until([]{return cpuEntered.load();},100ms));
    failScheduling.store(1);
    h.io.restart();h.io.run_for(10ms);
    h.worker->stop();
    EXPECT_TRUE(h.until([&]{return h.worker->stats().stopped;},1500ms));
    EXPECT_EQ(h.worker->stats().activeJobs,0);
    EXPECT_EQ(h.worker->stats().computing,0);
    EXPECT_EQ(h.worker->stats().pendingBytes,0);
}
TEST(RoomWorker, PoisonedJournalRejectsAlreadyActivatedRoomExecute)
{
    Harness h;const auto image=h.create(8);
    ASSERT_EQ(h.call("room.activate",h.activation(image)).status(),arena::rpc::OK);
    const auto other=h.create(7);failSync.store(true);
    ASSERT_EQ(h.call("room.stage",h.staging(other)).status(),arena::rpc::OUTCOME_UNKNOWN);
    EXPECT_FALSE(h.worker->stats().ready);
    EXPECT_EQ(h.call("room.execute",h.execution(image)).status(),arena::rpc::UNAVAILABLE);
}
''';p.write_text(s)
p=root/'tests/room/CMakeLists.txt';s=p.read_text().replace('target_link_options(arena_room_worker_tests PRIVATE -Wl,--wrap=fdatasync','target_link_options(arena_room_worker_tests PRIVATE -rdynamic -Wl,--wrap=_Znwm -Wl,--wrap=fdatasync');p.write_text(s)
p=root/'.cache/day35-worker/run-focused.py';s=p.read_text().replace("commands.append(('link',link))","link[1:1]=['-rdynamic','-Wl,--wrap=_Znwm']\ncommands.append(('link',link))");s=s.replace("'--gtest_filter=RoomWorker.UnrelatedExecuteDoesNotWaitForControlJournalAck'","'--gtest_filter=RoomWorker.TimerSchedulingFailureCannotStrandAcceptedCpuLoan:RoomWorker.PoisonedJournalRejectsAlreadyActivatedRoomExecute'")
# Timer/poison RED uses current fair Worker object, not the older377 global-busy library.
s=s.replace("if mode=='green':","if mode in ('green','red-fair'):")
s=s.replace("if mode=='red' else", "if mode in ('red','red-fair') else")
p.write_text(s)
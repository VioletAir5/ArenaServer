from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=root/'tests/room/RoomWorkerTest.cpp';s=p.read_text();start=s.index('        const auto* needle =');end=s.index('    return realNew(size);',start)
s=s[:start]+'''        const auto* needle=mode==2?"prepareCompletion":"ThreadPool6submit";
        bool point=false,ring=false;
        for(int i=0;i<n;++i)
        {
            Dl_info info{};
            if(!::dladdr(frames[i],&info)||!info.dli_sname) continue;
            if(mode==4)
            {
                point=point||std::strcmp(info.dli_sname,"_ZN7service4room10RoomWorker5State4pumpEv")==0;
                ring=ring||(std::strstr(info.dli_sname,"St4pairImm") &&
                     (std::strstr(info.dli_sname,"_Deque_base")||std::strstr(info.dli_sname,"St5deque")));
            }
            else point=point||std::strstr(info.dli_sname,needle)!=nullptr;
        }
        if(point&&(mode!=4||(ring&&size==512))&&failScheduling.exchange(0))
        {
            ++failedScheduling;
            const char message[]="[TEST-FAULT] targeted allocation rejected\\n";
            ::write(2,message,sizeof(message)-1);
            throw std::bad_alloc{};
        }
    }
'''+s[end:]
s+='''
TEST(RoomWorker, FailedReadyRingAllocationStillFinishesQuiescentShutdown)
{
    Harness h;h.close();
    h.start(256,16,true,[](auto& config){
        config.maxRoomJobs=128;
        config.maxRoomPendingBytes=1024*1024;
        config.maxPendingBytes=4*1024*1024;
        config.maxRoomPendingOperations=128;
    });
    h.client=std::make_unique<Client>(h.io.get_executor(),boost::asio::ip::tcp::endpoint{
        boost::asio::ip::address_v4::loopback(),h.worker->port()},256);
    const auto image=h.create();
    ASSERT_EQ(h.call("room.activate",h.activation(image)).status(),arena::rpc::OK);
    slowRoom.store(7);cpuEntered.store(false);failedScheduling.store(0);
    struct Reset {~Reset(){slowRoom.store(0);failScheduling.store(0);}} reset;
    std::vector<std::optional<arena::rpc::Response>> replies(97);
    auto submit=[&](std::size_t i){return h.client->call(h.request("room.execute",unwrap(wire::serializeMessage(h.execution(image)))),{},[&,i](auto r){replies[i]=std::move(r);});};
    auto first=submit(0);ASSERT_TRUE(first);
    ASSERT_TRUE(h.until([]{return cpuEntered.load();},100ms));
    for(std::size_t i=1;i<replies.size();++i)ASSERT_TRUE(submit(i));
    ASSERT_TRUE(h.until([&]{return h.worker->stats().activeJobs==97;},250ms));
    ASSERT_EQ(h.worker->stats().pendingOperations,97);
    ASSERT_EQ(h.worker->stats().computing,1);
    ASSERT_EQ(h.worker->stats().dropped,0);
    for(const auto& reply:replies)ASSERT_FALSE(reply.has_value());
    pb::HintRequest frozen;
    frozen.set_version(1);frozen.set_worker_id(h.worker->stats().workerId);
    frozen.set_owner_epoch(1);frozen.set_directory_revision(2);
    frozen.set_room_id(7);frozen.set_incarnation(9);
    ASSERT_EQ(h.call("room.freeze",frozen).status(),arena::rpc::OK);
    ASSERT_EQ(h.worker->stats().journalPending,0);
    ASSERT_EQ(h.worker->stats().activeRoutes,0);
    ASSERT_EQ(h.worker->stats().activeJobs,97);
    failScheduling.store(4);
    ASSERT_TRUE(h.until([]{return failedScheduling.load()==1;},1s));
    EXPECT_EQ(failScheduling.load(),0);
    EXPECT_TRUE(h.worker->stats().stopping);
    EXPECT_TRUE(h.until([&]{return h.worker->stats().stopped;},1500ms));
    EXPECT_EQ(h.worker->stats().activeJobs,0);
    EXPECT_EQ(h.worker->stats().pendingOperations,0);
    EXPECT_EQ(h.worker->stats().pendingBytes,0);
    EXPECT_EQ(h.worker->stats().computing,0);
    EXPECT_TRUE(h.worker->stats().journalClosed);
}
''';p.write_text(s)
p=root/'.cache/day35-worker/run-focused.py';s=p.read_text();s=s.replace("'--gtest_filter=RoomWorker.TimerSchedulingFailureCannotStrandAcceptedCpuLoan:RoomWorker.PoisonedJournalRejectsAlreadyActivatedRoomExecute'","'--gtest_filter=RoomWorker.FailedReadyRingAllocationStillFinishesQuiescentShutdown'");p.write_text(s)
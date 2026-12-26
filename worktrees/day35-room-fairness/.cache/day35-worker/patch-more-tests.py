from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=root/'tests/room/RoomWorkerTest.cpp';s=p.read_text()
s=s.replace('''        bool waitReady = true
    )''','''        bool waitReady = true,
        std::function<void(RoomWorker::Config&)> configure = {}
    )''',1)
s=s.replace('''        config.maxStages = 16;
        worker''','''        config.maxStages = 16;
        if (configure) configure(config);
        worker''',1)
s+='''
TEST(RoomWorker, RoomPhysicalLimitRejectsFloodWhileAnotherRoomAdvances)
{
    Harness h;h.close();
    h.start(8,16,true,[](auto& c){c.maxRoomJobs=2;});
    const auto a=h.create(7),b=h.create(8);
    ASSERT_EQ(h.call("room.activate",h.activation(a)).status(),arena::rpc::OK);
    ASSERT_EQ(h.call("room.activate",h.activation(b)).status(),arena::rpc::OK);
    slowRoom.store(7);cpuEntered.store(false);
    struct Reset{~Reset(){slowRoom.store(0);}}reset;
    std::optional<arena::rpc::Response> first,second,third;
    auto submit=[&](auto& result){return h.client->call(h.request("room.execute",unwrap(wire::serializeMessage(h.execution(a)))),{},[&result](auto r){result=std::move(r);});};
    auto one=submit(first);ASSERT_TRUE(one);ASSERT_TRUE(h.until([]{return cpuEntered.load();},100ms));
    auto two=submit(second);ASSERT_TRUE(two);
    ASSERT_TRUE(h.until([&]{return h.worker->stats().activeJobs==2;},100ms));
    auto three=submit(third);ASSERT_TRUE(three);
    ASSERT_TRUE(h.until([&]{return third.has_value();},100ms));
    EXPECT_EQ(third->status(),arena::rpc::OVERLOADED);
    EXPECT_FALSE(first.has_value());EXPECT_FALSE(second.has_value());
    EXPECT_EQ(h.worker->stats().pendingOperations,2);
    EXPECT_EQ(h.worker->stats().computing,1);
    EXPECT_GT(h.worker->stats().pendingBytes,0);
    EXPECT_GT(h.worker->stats().dropped,0);
    EXPECT_EQ(h.call("room.execute",h.execution(b)).status(),arena::rpc::OK);
    EXPECT_FALSE(first.has_value());EXPECT_FALSE(second.has_value());
    slowRoom.store(0);
    ASSERT_TRUE(h.until([&]{return first&&second;}));
    EXPECT_EQ(first->status(),arena::rpc::OK);EXPECT_EQ(second->status(),arena::rpc::OK);
    EXPECT_EQ(h.worker->stats().pendingOperations,0);
    EXPECT_EQ(h.worker->stats().pendingBytes,0);
    EXPECT_EQ(h.worker->stats().maxRoundOperations,1);
}
TEST(RoomWorker, EncodedByteBoundsAndActualOperationBudgetRejectBeforeCpu)
{
    for (int gate=0;gate<4;++gate)
    {
        Harness h;h.close();
        h.start(8,16,true,[&](auto& c){
            if(gate==0)c.maxRoomPendingBytes=1;
            if(gate==1)c.maxPendingBytes=1;
            if(gate==2)c.maxRoomPendingOperations=1;
            c.messageBudget=2;
        });
        const auto image=h.create();
        ASSERT_EQ(h.call("room.activate",h.activation(image)).status(),arena::rpc::OK);
        const auto rejected=h.execution(image,1,gate==3?std::vector<RuntimeCommand>{input(1),input(2)}:std::vector<RuntimeCommand>{input(1)});
        EXPECT_EQ(h.call("room.execute",rejected).status(),arena::rpc::OVERLOADED);
        EXPECT_EQ(h.worker->stats().computing,0);
        EXPECT_EQ(h.worker->stats().pendingBytes,0);
        EXPECT_EQ(h.worker->stats().pendingOperations,0);
        EXPECT_EQ(h.worker->stats().maxRoundOperations,0);
        if(gate==3)
        {
            EXPECT_EQ(h.call("room.execute",h.execution(image,1,{input(1)})).status(),arena::rpc::OK);
            EXPECT_EQ(h.worker->stats().maxRoundOperations,2);
        }
    }
}
TEST(RoomWorker, NewEpochDuringCpuFencesOldReplyBeforeDelivery)
{
    Harness h;
    const auto image=h.create();
    ASSERT_EQ(h.call("room.activate",h.activation(image)).status(),arena::rpc::OK);
    slowRoom.store(7);cpuEntered.store(false);
    struct Reset{~Reset(){slowRoom.store(0);}}reset;
    std::optional<arena::rpc::Response> result;
    auto call=h.client->call(h.request("room.execute",unwrap(wire::serializeMessage(h.execution(image)))),{},[&](auto r){result=std::move(r);});
    ASSERT_TRUE(call);ASSERT_TRUE(h.until([]{return cpuEntered.load();},100ms));
    ASSERT_EQ(h.call("room.activate",h.activation(image,2,2)).status(),arena::rpc::OK);
    EXPECT_FALSE(result.has_value());
    slowRoom.store(0);
    ASSERT_TRUE(h.until([&]{return result.has_value();}));
    EXPECT_EQ(result->status(),arena::rpc::CONFLICT);
    EXPECT_EQ(h.call("room.execute",h.execution(image,2)).status(),arena::rpc::OK);
}
'''
p.write_text(s)
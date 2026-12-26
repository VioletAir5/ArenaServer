from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
p=root/'tests/room/RoomWorkerTest.cpp';s=p.read_text()
s=s.replace('    failSync{false};','''    failSync{false};
std::atomic<std::uint64_t> slowRoom{0};
std::atomic<bool> cpuEntered{false};''',1)
point=s.index('namespace\n{\nusing namespace std::chrono_literals;')
s=s[:point]+'''
extern "C" std::expected<service::room::RuntimeProposal,service::room::RuntimeError>
realRoomStep(const service::room::RuntimeImage&,const service::room::RuntimeCutoff&)
asm("__real__ZN7service4room11RoomRuntime4stepERKNS0_12RuntimeImageERKNS0_13RuntimeCutoffE");
extern "C" std::expected<service::room::RuntimeProposal,service::room::RuntimeError>
wrappedRoomStep(const service::room::RuntimeImage&,const service::room::RuntimeCutoff&)
asm("__wrap__ZN7service4room11RoomRuntime4stepERKNS0_12RuntimeImageERKNS0_13RuntimeCutoffE");
extern "C" std::expected<service::room::RuntimeProposal,service::room::RuntimeError>
wrappedRoomStep(const service::room::RuntimeImage& image,const service::room::RuntimeCutoff& cutoff)
{
    if (slowRoom.load()==image.actor.roomId.value())
    {
        cpuEntered.store(true);
        const auto until=std::chrono::steady_clock::now()+std::chrono::milliseconds(500);
        while (std::chrono::steady_clock::now()<until) std::atomic_signal_fence(std::memory_order_seq_cst);
    }
    return realRoomStep(image,cutoff);
}
'''+s[point:]
s+='''
TEST(RoomWorker, SlowRoomCannotOccupyOwnerOrAnotherRoomCpuSlot)
{
    Harness h;
    const auto a=h.create(7),b=h.create(8);
    ASSERT_EQ(h.call("room.activate",h.activation(a)).status(),arena::rpc::OK);
    ASSERT_EQ(h.call("room.activate",h.activation(b)).status(),arena::rpc::OK);
    slowRoom.store(7); cpuEntered.store(false);
    struct Reset {~Reset(){slowRoom.store(0);}} reset;
    std::optional<arena::rpc::Response> ar,br;
    auto ac=h.client->call(h.request("room.execute",unwrap(wire::serializeMessage(h.execution(a)))),{},[&](auto r){ar=std::move(r);});
    ASSERT_TRUE(ac);ASSERT_TRUE(h.until([]{return cpuEntered.load();},100ms));
    auto bc=h.client->call(h.request("room.execute",unwrap(wire::serializeMessage(h.execution(b)))),{},[&](auto r){br=std::move(r);});
    ASSERT_TRUE(bc);ASSERT_TRUE(h.until([&]{return br.has_value();},100ms));
    EXPECT_EQ(br->status(),arena::rpc::OK);EXPECT_FALSE(ar.has_value());
    EXPECT_GE(h.worker->stats().activeJobs,1);
    ac->cancel();
    ASSERT_TRUE(h.until([&]{return ar.has_value();},100ms));
    EXPECT_EQ(ar->status(),arena::rpc::CANCELLED);
    EXPECT_GE(h.worker->stats().activeJobs,1);
    h.worker->stop();EXPECT_FALSE(h.worker->stats().stopped);
    ASSERT_TRUE(h.until([&]{return h.worker->stats().stopped;}));
    EXPECT_EQ(h.worker->stats().activeJobs,0);
    EXPECT_EQ(h.worker->stats().pendingOperations,0);
    EXPECT_EQ(h.worker->stats().pendingBytes,0);
}
'''
p.write_text(s)
p=root/'tests/room/CMakeLists.txt';s=p.read_text();s=s.replace('target_link_options(arena_room_worker_tests PRIVATE -Wl,--wrap=fdatasync','target_link_options(arena_room_worker_tests PRIVATE -Wl,--wrap=fdatasync\n    -Wl,--wrap=_ZN7service4room11RoomRuntime4stepERKNS0_12RuntimeImageERKNS0_13RuntimeCutoffE');p.write_text(s)
p=root/'.cache/day35-worker/run-focused.py';s=p.read_text();s=s.replace("commands.append(('link',link))","link.insert(1,'-Wl,--wrap=_ZN7service4room11RoomRuntime4stepERKNS0_12RuntimeImageERKNS0_13RuntimeCutoffE')\ncommands.append(('link',link))");p.write_text(s)
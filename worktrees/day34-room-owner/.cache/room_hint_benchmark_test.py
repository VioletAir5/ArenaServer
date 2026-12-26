from pathlib import Path
p=Path('tests/lobby/RoomCoordinatorTest.cpp');s=p.read_text();s=s.replace('#include <cstdlib>','#include <cstdlib>\n#include <ctime>\n#include <iostream>');s=s.replace('''                            arena::rpc::Response parsed;
                            if (!parsed.ParseFromString(''','''                            if(self->method=="room.freeze" || self->method=="room.retire")
                                ++self->owner.hints;
                            arena::rpc::Response parsed;
                            if (!parsed.ParseFromString(''');s=s.replace('    std::size_t executions{0};','    std::size_t executions{0}, hints{0};');s=s.replace('    Stack()\n','    explicit Stack(std::size_t maxRooms=32)\n');s=s.replace('        config.rooms.maxRooms = 32;','        config.rooms.maxRooms = maxRooms;')
idx=s.rindex('} // namespace');s=s[:idx]+'''TEST(RoomCoordinator, RetiredHistoryIdleDiagnosticKeepsExactHintsBounded)
{
    Stack s(512);
    ReplyProxy proxy(s.io,s.a->port());s.proxyA=proxy.port();s.reload();
    constexpr std::size_t rooms=450;
    const auto owner=s.a->stats().workerId;
    for(std::size_t start=0;start<rooms;start+=64)
    {
        std::vector<RoomDirectoryCommand> changes;
        for(auto index=start;index<rooms && index<start+64;++index)
        {
            const RoomIdentity id{1000+index,1000+index};
            auto runtime=service::room::RoomRuntime::create(service::room::RoomId{id.room},id.incarnation,{});
            ASSERT_TRUE(runtime);auto packed=rw::packImage(*runtime,0);ASSERT_TRUE(packed);
            RoomWorkerImage image{packed->physical_tick(),packed->checksum(),0,packed->opaque(),packed->logical_tick()};
            changes.push_back(RoomCreate{id,owner,image});
            changes.push_back(RoomRetire{id,owner,1,0,packed->fingerprint()});
        }
        s.transact([&](auto& work,auto complete){
            work.meta.set_incarnation_high_water(1000+std::min(rooms,start+64)-1);
            work.roomChanges=changes;Stack::capture(complete);
        });
    }
    ASSERT_EQ(s.authority->snapshot()->directory->size(),rooms);
    ASSERT_TRUE(s.until([&]{return proxy.hints==rooms && !s.coordinator->stats().walInflight && !s.authority->stats().pending;},4s));
    EXPECT_TRUE(s.authority->snapshot()->roomImages.empty());
    const auto cpuBefore=std::clock();const auto wallBefore=std::chrono::steady_clock::now();
    s.io.restart();s.io.run_for(250ms);
    const auto cpuNanos=static_cast<std::uint64_t>((std::clock()-cpuBefore)*(1'000'000'000.0/CLOCKS_PER_SEC));
    const auto wallNanos=std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-wallBefore).count();
    RecordProperty("retired_rooms",rooms);RecordProperty("idle_cpu_ns",std::to_string(cpuNanos));RecordProperty("idle_wall_ns",std::to_string(wallNanos));
    std::cout<<"retired_idle rooms="<<rooms<<" cpu_ns="<<cpuNanos<<" wall_ns="<<wallNanos<<" hints="<<proxy.hints<<'\\n';
    EXPECT_EQ(proxy.hints,rooms);
    s.stopCoordinator();
}
'''+s[idx:];p.write_text(s)
from pathlib import Path
import shlex,subprocess,json,time,hashlib
root=Path.cwd(); out=root/'.cache/orphan-stage-audit'; out.mkdir(exist_ok=True)
source=(root/'tests/lobby/RoomCoordinatorTest.cpp').read_text()
source=source.replace('if (self->method == "room.execute")','if (self->method == self->owner.holdMethod)')
source=source.replace('bool holdNext{false}, holdNextHint{false};','bool holdNext{false}, holdNextHint{false};\n    std::string holdMethod{"room.execute"};')
source+='''
TEST(RoomCoordinatorOrphanAudit, ExpiredInitialStageMustNotRetainHeavyCacheAfterRestart)
{
    Stack s;
    ReplyProxy pa(s.io, s.a->port()), pb(s.io, s.b->port());
    pa.holdMethod = pb.holdMethod = "room.stage";
    pa.holdNext = pb.holdNext = true;
    s.proxyA = pa.port(); s.proxyB = pb.port(); s.reload();
    const auto id = s.reserve();
    ASSERT_TRUE(s.until([&] { return bool(pa.held) || bool(pb.held); }));
    ASSERT_EQ(s.a->stats().stages + s.b->stats().stages, 1);
    ASSERT_EQ(s.authority->snapshot()->directory->find(id), nullptr);
    s.elapsed += 11000;
    pa.release(); pb.release(); s.coordinator->wake();
    ASSERT_TRUE(s.until([&] { return s.authority->snapshot()->meta.pending_rooms_size() == 0 && s.coordinator->stats().inflight == 0; }));
    ASSERT_EQ(s.authority->snapshot()->directory->find(id), nullptr);
    const auto before = s.a->stats().stages + s.b->stats().stages;
    const auto bytesBefore = s.a->stats().cacheBytes + s.b->stats().cacheBytes;
    s.stopCoordinator();
    s.a->stop(); s.b->stop();
    ASSERT_TRUE(s.until([&] { return s.a->stats().stopped && s.b->stats().stopped; }));
    s.a.reset(); s.b.reset();
    s.a=s.openWorker("room-a"); s.b=s.openWorker("room-b");
    const auto after = s.a->stats().stages + s.b->stats().stages;
    std::cout << "ORPHAN_FACTS {\\"before_restart_stages\\":" << before << ",\\"after_restart_stages\\":" << after << ",\\"cache_bytes\\":" << bytesBefore << ",\\"pending_rooms\\":0,\\"directory_route\\":false}\\n";
    EXPECT_EQ(after, 0);
}
'''
(out/'repro.cpp').write_text(source)
flags=(root/'build/tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/flags.make').read_text()
args=[]
for name in ('CXX_DEFINES','CXX_INCLUDES','CXX_FLAGS'):
 args+=shlex.split(next(line.split(' = ',1)[1] for line in flags.splitlines() if line.startswith(name+' = ')))
cmd=['/usr/bin/g++-15',*args,'-c',str(out/'repro.cpp'),'-o',str(out/'repro.o')]
with (out/'build.log').open('w') as log:
 p=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT); assert p.returncode==0
 link=shlex.split((root/'build/tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt').read_text())
 link[link.index('CMakeFiles/arena_lobby_room_coordinator_tests.dir/RoomCoordinatorTest.cpp.o')]=str(out/'repro.o')
 link[link.index('-o')+1]=str(out/'repro')
 p=subprocess.run(link,cwd=root/'build/tests/lobby',stdout=log,stderr=subprocess.STDOUT); assert p.returncode==0
start=time.monotonic()
p=subprocess.run([str(out/'repro'),'--gtest_filter=RoomCoordinatorOrphanAudit.*','--gtest_output=xml:'+str(out/'red.xml')],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=30)
(out/'red.log').write_text(p.stdout)
result=dict(exit_code=p.returncode,seconds=time.monotonic()-start,cache_only=True,production_edits=False,output=p.stdout)
(out/'red.json').write_text(json.dumps(result,indent=2)+'\n'); print(json.dumps(result))
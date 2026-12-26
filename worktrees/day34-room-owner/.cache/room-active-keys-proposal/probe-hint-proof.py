from pathlib import Path
import subprocess,json,shlex,time,hashlib
root=Path.cwd();out=root/'.cache/coordinator-probe-hint-fence';out.mkdir(exist_ok=True)
source=root/'tests/lobby/RoomCoordinatorTest.cpp'; text=source.read_text();start=text.index('TEST(\n    RoomCoordinator,\n    FrozenHintReplyCannotResolveNewCommittedRetirementIntent\n)');end=text.index('TEST(\n',start+5);part=text[start:end]
idx=part.index('''    ASSERT_TRUE(s.until(
        [&]
        {
            return source.held''')
part=part[:idx]+'''    ASSERT_TRUE(s.until([&] { return prepared->has_value(); }, 300ms));
    ASSERT_FALSE(**prepared);
    EXPECT_EQ((**prepared).error(), arena::rpc::UNAVAILABLE);
    EXPECT_FALSE(source.held);
    EXPECT_EQ(s.authority->snapshot()->directory->find(id)->ownerEpoch, 1);
    s.stopCoordinator();
}
'''
probe=out/'probe.cpp';probe.write_text(text[:start]+part+text[end:]);obj=out/'probe.o';exe=out/'probe';build=root/'build/tests/lobby';flags=(build/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/flags.make').read_text();opts={}
for line in flags.splitlines():
 if ' = ' in line:
  key,value=line.split(' = ',1);opts[key]=shlex.split(value)
compile=['/usr/bin/g++-15']+opts['CXX_DEFINES']+opts['CXX_INCLUDES']+opts['CXX_FLAGS']+['-c',str(probe),'-o',str(obj)]
link=shlex.split((build/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt').read_text());link[link.index('CMakeFiles/arena_lobby_room_coordinator_tests.dir/RoomCoordinatorTest.cpp.o')]=str(obj);link[link.index('-o')+1]=str(exe)
commands=[compile,link,[str(exe),'--gtest_filter=RoomCoordinator.FrozenHintReplyCannotResolveNewCommittedRetirementIntent','--gtest_output=xml:'+str(out/'proof.xml')]]
evidence={'commands':commands,'original_source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'coordinator_lib_sha256':hashlib.sha256((root/'build/services/lobby/libarena_lobby_room_coordinator.a').read_bytes()).hexdigest(),'runs':[]}
for idx,cmd in enumerate(commands):
 start=time.monotonic()
 with (out/('proof-'+str(idx)+'.log')).open('w') as log:r=subprocess.run(cmd,cwd=build if idx==1 else root,stdout=log,stderr=subprocess.STDOUT)
 evidence['runs'].append(dict(rc=r.returncode,elapsed=time.monotonic()-start));print(json.dumps(evidence['runs'][-1]),flush=True)
 if r.returncode:break
(out/'proof.json').write_text(json.dumps(evidence,indent=2)+'\n');print((out/('proof-'+str(idx)+'.log')).read_text()[-6000:]);raise SystemExit(r.returncode)
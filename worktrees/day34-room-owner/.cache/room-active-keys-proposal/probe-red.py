from pathlib import Path
import subprocess,json,shlex,time,hashlib
root=Path.cwd();out=root/'.cache/coordinator-probe-fence';out.mkdir(exist_ok=True)
obj=out/'red.o';exe=out/'red';build=root/'build/tests/lobby';flags=(build/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/flags.make').read_text(); opts={}
for line in flags.splitlines():
 if ' = ' in line:
  key,value=line.split(' = ',1);opts[key]=shlex.split(value)
source=root/'tests/lobby/RoomCoordinatorTest.cpp'
compile=['/usr/bin/g++-15']+opts['CXX_DEFINES']+opts['CXX_INCLUDES']+opts['CXX_FLAGS']+['-c',str(source),'-o',str(obj)]
link=shlex.split((build/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt').read_text());link[link.index('CMakeFiles/arena_lobby_room_coordinator_tests.dir/RoomCoordinatorTest.cpp.o')]=str(obj);link[link.index('-o')+1]=str(exe)
commands=[compile,link,[str(exe),'--gtest_filter=RoomCoordinator.ReloadFencesReadinessAndOldHealthCannotQualifyNewRoute','--gtest_output=xml:'+str(out/'red.xml')]]
evidence={'commands':commands,'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'coordinator_lib_sha256':hashlib.sha256((root/'build/services/lobby/libarena_lobby_room_coordinator.a').read_bytes()).hexdigest(),'runs':[]}
for idx,cmd in enumerate(commands):
 start=time.monotonic()
 with (out/('red-'+str(idx)+'.log')).open('w') as log:r=subprocess.run(cmd,cwd=build if idx==1 else root,stdout=log,stderr=subprocess.STDOUT)
 evidence['runs'].append(dict(rc=r.returncode,elapsed=time.monotonic()-start));print(json.dumps(evidence['runs'][-1]),flush=True)
 if r.returncode:break
(out/'red.json').write_text(json.dumps(evidence,indent=2)+'\n');print((out/('red-'+str(idx)+'.log')).read_text()[-6000:]);raise SystemExit(0)
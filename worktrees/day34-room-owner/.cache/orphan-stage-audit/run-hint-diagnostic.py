from pathlib import Path
import subprocess,shlex,json,time
root=Path.cwd();out=root/'.cache/orphan-stage-audit'
flags=(root/'build/tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/flags.make').read_text();args=[]
for name in ('CXX_DEFINES','CXX_INCLUDES','CXX_FLAGS'):
 args+=shlex.split(next(line.split(' = ',1)[1] for line in flags.splitlines() if line.startswith(name+' = ')))
cmd=['/usr/bin/g++-15',*args,'-c',str(out/'hint-diagnostic.cpp'),'-o',str(out/'hint-diagnostic.o')]
with (out/'hint-diagnostic-build.log').open('w') as log:
 p=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT); assert p.returncode==0
 link=shlex.split((root/'build/tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt').read_text())
 link[link.index('CMakeFiles/arena_lobby_room_coordinator_tests.dir/RoomCoordinatorTest.cpp.o')]=str(out/'hint-diagnostic.o');link[link.index('-o')+1]=str(out/'hint-diagnostic')
 p=subprocess.run(link,cwd=root/'build/tests/lobby',stdout=log,stderr=subprocess.STDOUT); assert p.returncode==0
start=time.monotonic()
p=subprocess.run([str(out/'hint-diagnostic'),'--gtest_repeat=3','--gtest_output=xml:'+str(out/'hint-diagnostic.xml')],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=60)
(out/'hint-diagnostic.log').write_text(p.stdout)
r=dict(exit_code=p.returncode,seconds=time.monotonic()-start,cache_only=True,lines=[l for l in p.stdout.splitlines() if any(k in l for k in ('hint_statuses','retired_idle','FAILED','Repeating'))]);(out/'hint-diagnostic.json').write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r))
import subprocess,json,time,os
from pathlib import Path
out=Path('.cache/room-coordinator-acceptance')
for stem,binary in [('prepare-green-full','build/tests/lobby/arena_lobby_room_coordinator_tests'),('worker-green-4','build/tests/room/arena_room_worker_tests')]:
 t=time.monotonic();cmd=[binary,'--gtest_output=xml:'+str(out/(stem+'.xml'))]
 with (out/(stem+'.log')).open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1'},timeout=90)
 (out/(stem+'.json')).write_text(json.dumps({'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t}))
 print(stem,r.returncode,(out/(stem+'.log')).read_text()[-6000:])
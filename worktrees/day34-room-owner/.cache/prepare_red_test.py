import subprocess,json,time,os
from pathlib import Path
out=Path('.cache/room-coordinator-acceptance');stem='prepare-red';cmd=['build/tests/lobby/arena_lobby_room_coordinator_tests','--gtest_filter=RoomCoordinator.PrepareUsesOwnerFenceWhileAnAlreadyCalculatedTickCommitsAheadOfIt','--gtest_output=xml:'+str(out/(stem+'.xml'))];t=time.monotonic()
with (out/(stem+'.log')).open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=35,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1'})
(out/(stem+'.json')).write_text(json.dumps({'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t}));print(r.returncode,(out/(stem+'.log')).read_text()[-7000:])
import subprocess,json,time,os
from pathlib import Path
out=Path('.cache/room-coordinator-acceptance');out.mkdir(exist_ok=True)
cmd=['cmake','--build','build','--target','arena_lobby_room_coordinator_tests','arena_room_worker_tests','-j2']
t=time.monotonic()
with (out/'prepare-final-build.log').open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT)
(out/'prepare-final-build.json').write_text(json.dumps({'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t}))
print(r.returncode, (out/'prepare-final-build.log').read_text()[-6500:])
import subprocess,json,time
from pathlib import Path
out=Path('.cache/room-coordinator-acceptance')
for stem,cmd in [('lanes-final-configure',['cmake','-S','.','-B','build']),('lanes-final-build',['cmake','--build','build','--target','arena_lobby_room_coordinator_tests','arena_room_worker_tests','ArenaLobby','ArenaRoom','arena_replay','arena_replay_export','arena_room_fsync_fault','-j2'])]:
 t=time.monotonic()
 with (out/(stem+'.log')).open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT)
 (out/(stem+'.json')).write_text(json.dumps({'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t}))
 print(stem,r.returncode,(out/(stem+'.log')).read_text()[-1700:])
 if r.returncode:break
from pathlib import Path
import subprocess,json,time,hashlib
out=Path('.cache/room-query-acceptance');out.mkdir(exist_ok=True)
files=['services/room/include/room/RoomQuery.h','services/room/src/RoomQuery.cpp','services/room/src/RoomRuntime.cpp','tests/room/RoomQueryTest.cpp','tests/room/RoomRuntimeTest.cpp','services/room/worker/src/RoomWorker.cpp','tests/room/RoomWorkerTest.cpp']
def manifest():return {p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files}
before=manifest()
commands=[('configure-1',['cmake','-S','.','-B','build']),('build-1',['cmake','--build','build','--target','arena_room_query_tests','arena_room_runtime_tests','arena_room_worker_tests','-j2'])]
for stem,cmd in commands:
 t=time.monotonic()
 with (out/(stem+'.log')).open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT)
 result={'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t,'before':before,'after':manifest(),'source_stable':before==manifest()}
 (out/(stem+'.json')).write_text(json.dumps(result,indent=2))
 print(stem,r.returncode,(out/(stem+'.log')).read_text()[-6000:])
 if r.returncode:break
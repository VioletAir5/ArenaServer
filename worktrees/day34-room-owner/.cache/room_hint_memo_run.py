from pathlib import Path
import subprocess,json,time,hashlib,os
out=Path('.cache/room-hint-memo')
files=['services/lobby/include/lobby/RoomDirectory.h','services/lobby/src/RoomMigration.cpp','services/lobby/include/lobby/RoomCoordinator.h','services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp']
def manifest():return {p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files}
for stem,cmd in [('memo-build-1',['cmake','--build','build','--target','arena_lobby_room_coordinator_tests','arena_room_migration_tests','-j2']),('memo-coordinator-1',['build/tests/lobby/arena_lobby_room_coordinator_tests','--gtest_output=xml:'+str(out/'memo-coordinator-1.xml')]),('memo-migration-1',['build/tests/lobby/arena_room_migration_tests','--gtest_output=xml:'+str(out/'memo-migration-1.xml')])]:
 before=manifest();t=time.monotonic()
 with (out/(stem+'.log')).open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=240,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1'})
 after=manifest();(out/(stem+'.json')).write_text(json.dumps({'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t,'before':before,'after':after,'source_stable':before==after},indent=2))
 print(stem,r.returncode,(out/(stem+'.log')).read_text()[-9000:])
 if r.returncode:break
from pathlib import Path
import subprocess,json,time,hashlib,os,xml.etree.ElementTree as ET
out=Path('.cache/room-query-acceptance')
files=['services/room/include/room/RoomQuery.h','services/room/src/RoomQuery.cpp','services/room/src/RoomRuntime.cpp','tests/room/RoomQueryTest.cpp','tests/room/RoomRuntimeTest.cpp','services/room/worker/src/RoomWorker.cpp','tests/room/RoomWorkerTest.cpp']
def manifest():return {p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files}
for name,expected in [('query',6),('runtime',15),('worker',13)]:
 stem=name+'-1';binary='build/tests/room/arena_room_'+name+'_tests';cmd=[binary,'--gtest_output=xml:'+str(out/(stem+'.xml'))];before=manifest();t=time.monotonic()
 with (out/(stem+'.log')).open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1'},timeout=90)
 tree=ET.parse(out/(stem+'.xml')).getroot();after=manifest();accepted=r.returncode==0 and int(tree.attrib['tests'])==expected and int(tree.attrib.get('failures',0))==0 and before==after
 (out/(stem+'.json')).write_text(json.dumps({'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t,'accepted':accepted,'expected_tests':expected,'actual_tests':tree.attrib,'before':before,'after':after,'source_stable':before==after},indent=2))
 print(stem,'accepted',accepted,(out/(stem+'.log')).read_text()[-6000:])
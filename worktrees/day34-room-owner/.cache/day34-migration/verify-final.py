import subprocess, pathlib, sys, hashlib, json, time, datetime, xml.etree.ElementTree as ET
root=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner'); logs=root/'.cache/day34-migration'
files=['services/lobby/include/lobby/RoomService.h','services/lobby/src/RoomService.cpp','services/lobby/src/AuthorityCodec.cpp','services/lobby/proto/lobby_state.proto','tests/lobby/CMakeLists.txt','tests/lobby/RoomAggregateTest.cpp','services/lobby/include/lobby/RoomDirectory.h','services/lobby/src/RoomDirectory.cpp','services/lobby/include/lobby/RoomMigration.h','services/lobby/src/RoomMigration.cpp','tests/lobby/RoomMigrationTest.cpp','services/lobby/CMakeLists.txt','services/lobby/include/lobby/DurableStateStore.h','services/lobby/src/DurableStateStore.cpp','tests/lobby/DurableStateStoreTest.cpp']
def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()
source={p:digest(root/p) for p in files}
targets={'arena_room_migration_tests':18,'arena_lobby_state_tests':16,'arena_room_aggregate_tests':5,'arena_room_service_recovery_tests':11,'arena_lobby_codec_tests':9,'arena_lobby_authority_tests':13,'arena_lobby_service_tests':16}
args=['cmake','--build','build','--target',*targets.keys(),'-j4']
print('START final build',flush=True)
with (logs/'build-final.log').open('w') as out: result=subprocess.run(args,cwd=root,stdout=out,stderr=subprocess.STDOUT)
print('EXIT final build',result.returncode,flush=True)
if result.returncode:
 print((logs/'build-final.log').read_text()[-14000:],flush=True);sys.exit(result.returncode)
results=[]; failed=False
for target,expected in targets.items():
 binary=root/'build/tests/lobby'/target; before=digest(binary); xml=logs/(target+'-final.xml'); log=logs/(target+'-final.log')
 print('START',target,'sha256',before,flush=True); start=time.monotonic()
 with log.open('w') as out:
  try: run=subprocess.run([str(binary),'--gtest_output=xml:'+str(xml)],cwd=root,stdout=out,stderr=subprocess.STDOUT,timeout=90);code=run.returncode
  except subprocess.TimeoutExpired: code=124
 entry={'target':target,'exitCode':code,'seconds':time.monotonic()-start,'expectedTests':expected,'binarySha256':before,'binaryUnchanged':digest(binary)==before,'log':str(log),'xml':str(xml)}
 if xml.exists(): entry['gtest']=ET.parse(xml).getroot().attrib
 tests=int(entry.get('gtest',{}).get('tests','0'));failures=int(entry.get('gtest',{}).get('failures','1'));errors=int(entry.get('gtest',{}).get('errors','1'))
 entry['passed']=code==0 and tests==expected and failures==0 and errors==0 and entry['binaryUnchanged'];failed|=not entry['passed'];results.append(entry)
 print('EXIT',target,code,'tests',tests,'passed',entry['passed'],flush=True)
 if not entry['passed']: print(log.read_text()[-14000:],flush=True)
unchanged=source=={p:digest(root/p) for p in files}; failed|=not unchanged
proof={'finishedAt':datetime.datetime.now(datetime.timezone.utc).isoformat(),'sourceBaseline':'b51956d9053cf06b0daa23b552409441b8603bc8','sourceSha256':source,'sourceUnchangedAcrossBuildAndTests':unchanged,'buildExitCode':result.returncode,'results':results,'totalTests':sum(int(e.get('gtest',{}).get('tests','0')) for e in results),'allPassed':not failed}
(logs/'final-green.json').write_text(json.dumps(proof,indent=2)+'\n'); print('FINAL',json.dumps({'allPassed':proof['allPassed'],'totalTests':proof['totalTests'],'sourceUnchanged':unchanged}),flush=True)
sys.exit(1 if failed else 0)
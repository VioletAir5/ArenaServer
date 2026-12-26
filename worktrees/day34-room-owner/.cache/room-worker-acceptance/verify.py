import hashlib,json,os,subprocess,sys,time
from pathlib import Path
root=Path(__file__).resolve().parents[2]
out=root/'.cache/room-worker-acceptance'
build=root/'build'
targets=['arena_room_wire_tests','arena_room_worker_tests','arena_room_runtime_tests','arena_atomic_journal_tests','arena_lobby_room_client_tests','ArenaRoom']
binaries=[build/'tests/room'/x for x in targets[:3]]+[build/'tests/shared/persistence/arena_atomic_journal_tests',build/'tests/lobby/arena_lobby_room_client_tests',build/'services/room/worker/ArenaRoom']
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def sources():
    selected=set()
    for directory in ['domain/include','shared/include','shared/src','shared/proto','services/room','services/lobby/include/lobby/RoomClient.h','services/lobby/src/RoomClient.cpp','tests/room/RoomWireTest.cpp','tests/room/RoomWorkerTest.cpp','tests/room/RoomRuntimeTest.cpp','tests/lobby/RoomClientTest.cpp','tests/shared/persistence/AtomicJournalTest.cpp']:
        path=root/directory
        for file in ([path] if path.is_file() else path.rglob('*')):
            if file.is_file() and file.suffix in {'.h','.cpp','.proto','.txt'}:selected.add(file)
    for path in ['CMakeLists.txt','shared/CMakeLists.txt','tests/room/CMakeLists.txt','tests/lobby/CMakeLists.txt','tests/shared/persistence/CMakeLists.txt']:
        if (root/path).is_file():selected.add(root/path)
    values={str(p.relative_to(root)):sha(p) for p in sorted(selected)}
    return {'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'files':values,'manifest_sha256':hashlib.sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()}
mode=sys.argv[1];label=sys.argv[2]
if mode=='configure':command=['cmake','-S',str(root),'-B',str(build)]
elif mode=='build':command=['cmake','--build',str(build),'--target',*targets,'--parallel','4']
elif mode=='test':
    name=sys.argv[3];matches=[p for p in binaries if p.name==name]
    if len(matches)!=1:raise SystemExit('unknown binary')
    command=[str(matches[0]),'--gtest_output=xml:'+str(out/(label+'.xml'))]
else:raise SystemExit('unknown mode')
report={'mode':mode,'label':label,'command':command,'source_before':sources(),'started_unix_ns':time.time_ns()}
with (out/(label+'.log')).open('wb') as log:
    try:result=subprocess.run(command,cwd=root,stdout=log,stderr=subprocess.STDOUT,timeout=900);code=result.returncode
    except subprocess.TimeoutExpired:code=124
report.update(exit_code=code,finished_unix_ns=time.time_ns(),source_after=sources(),binaries={str(p.relative_to(root)):sha(p) for p in binaries if p.is_file()})
(out/(label+'.json')).write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({'label':label,'exit_code':code,'log':str(out/(label+'.log')),'source_sha256':report['source_before']['manifest_sha256'],'source_unchanged':report['source_before']==report['source_after']}),flush=True)
print((out/(label+'.log')).read_text(errors='replace')[-10000:],flush=True)
sys.exit(code)
import hashlib,json,subprocess,time
from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
out=root/'.cache/day34-authority'
out.mkdir(parents=True,exist_ok=True)
targets=['arena_lobby_replay_tests','arena_room_runtime_tests','arena_room_wire_tests']
commands=[['cmake','-S','.', '-B','build'], ['cmake','--build','build','--parallel','2','--target',*targets]]
evidence={'started':time.time(),'commands':[],'source':{}}
for relative in ['services/lobby/src/LobbyAuthority.cpp','services/lobby/src/AuthorityCodec.cpp','services/lobby/src/LegacyRoomImport.cpp','services/room/src/RoomRuntime.cpp','services/room/worker/src/RoomWire.cpp','tests/lobby/LobbyAuthorityTest.cpp','tests/lobby/AuthorityCodecTest.cpp']:
    evidence['source'][relative]=hashlib.sha256((root/relative).read_bytes()).hexdigest()
for i,command in enumerate(commands):
    log=out/f'focused-final-{i}.log'
    start=time.time()
    with log.open('w') as stream:
        result=subprocess.run(command,cwd=root,stdout=stream,stderr=subprocess.STDOUT)
    evidence['commands'].append({'argv':command,'exit':result.returncode,'seconds':time.time()-start,'log':str(log.relative_to(root))})
    (out/'focused-final-evidence.json').write_text(json.dumps(evidence,indent=2))
    print(json.dumps(evidence['commands'][-1]),flush=True)
    if result.returncode:
        print(log.read_text()[-15000:],flush=True)
        raise SystemExit(result.returncode)
print('FOCUSED_BUILD_PASS',flush=True)
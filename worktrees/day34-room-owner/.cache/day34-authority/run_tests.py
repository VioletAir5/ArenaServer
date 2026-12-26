import hashlib,json,subprocess,time
from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
out=root/'.cache/day34-authority'
targets=['arena_lobby_replay_tests','arena_room_runtime_tests','arena_room_wire_tests']
evidence={'runs':[]}
for target in targets:
    binary=root/'build/tests'/('room' if target in ['arena_room_runtime_tests','arena_room_wire_tests'] else 'lobby')/target
    command=[str(binary),'--gtest_color=no',f'--gtest_output=xml:{out/str(target+".xml")}']
    log=out/f'{target}.log'
    start=time.time()
    with log.open('w') as stream:
        result=subprocess.run(command,cwd=root,stdout=stream,stderr=subprocess.STDOUT,timeout=90)
    entry={'target':target,'sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),'exit':result.returncode,'seconds':time.time()-start,'log':str(log.relative_to(root))}
    evidence['runs'].append(entry)
    (out/'focused-test-tail-evidence.json').write_text(json.dumps(evidence,indent=2))
    print(json.dumps(entry),flush=True)
    print(log.read_text()[-18000:] if result.returncode else log.read_text()[-500:],flush=True)
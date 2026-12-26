from pathlib import Path
import subprocess, hashlib, json, time, sys
root=Path.cwd(); out=root/'.cache/room-active-keys-proposal'; out.mkdir(exist_ok=True)
label=sys.argv[1]; command=sys.argv[2:]
files=['services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp']
def hashes(): return {p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in files}
before=hashes(); started=time.monotonic()
with (out/(label+'.log')).open('w') as log: result=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT)
evidence=dict(command=command,returncode=result.returncode,elapsed=time.monotonic()-started,before=before,after=hashes()); evidence['source_stable']=evidence['before']==evidence['after']
(out/(label+'.json')).write_text(json.dumps(evidence,indent=2)+'\n'); print(json.dumps(evidence),flush=True)
print((out/(label+'.log')).read_text()[-10000:]); raise SystemExit(result.returncode)
import hashlib,json,subprocess,sys,time
from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');cache=root/'.cache/day35-marker';phase=sys.argv[1];out=cache/phase
binary=out/'arena_lobby_room_coordinator_tests';filt=sys.argv[2] if len(sys.argv)>2 else 'RoomCoordinator.*'
args=[str(binary),'--gtest_filter='+filt,'--gtest_output=xml:'+str(out/'result.xml')]
start=time.monotonic();run=subprocess.run(args,cwd=root,capture_output=True,timeout=90);(out/'result.log').write_bytes(run.stdout+run.stderr)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
evidence={'phase':phase,'argv':args,'exitCode':run.returncode,'seconds':time.monotonic()-start,'binarySha256':sha(binary),'sourceSha256':{p:sha(root/p) for p in ['services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp']},'buildManifest':str(out/'build-manifest.json')}
(out/'run-evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');print(run.stdout.decode(errors='replace'));print(run.stderr.decode(errors='replace'));print(json.dumps(evidence))
sys.exit(run.returncode)
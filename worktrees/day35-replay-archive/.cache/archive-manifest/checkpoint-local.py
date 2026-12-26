from pathlib import Path
import subprocess,json,hashlib
root=Path(__file__).resolve().parents[2]
def git(*args):return subprocess.check_output(['git',*args],cwd=root,text=True).strip()
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert git('branch','--show-current')=='codex/day35-replay-archive'
assert git('rev-parse','HEAD')=='69a3d2551a4b113aab8e0ccb17707f8c6acd4e89'
assert not git('diff','--cached','--name-only')
evidence=root/'.cache/archive-manifest/normal-20261104-231230-green/final-summary.json';summary=json.loads(evidence.read_text());allowed=summary['source_sha']
explicit={'services/lobby/include/lobby/ReplayArchiveStore.h','services/lobby/src/ReplayArchiveStore.cpp','tests/lobby/ReplayArchiveStoreTest.cpp','services/lobby/include/lobby/RoomDirectory.h','services/lobby/include/lobby/RoomMigration.h','services/lobby/src/RoomDirectory.cpp','services/lobby/src/RoomMigration.cpp','services/lobby/proto/lobby_state.proto','tests/lobby/RoomArchiveMigrationTest.cpp','services/lobby/CMakeLists.txt','tests/lobby/CMakeLists.txt'}
assert set(allowed)==explicit and len(allowed)==11
assert all(sha(root/p)==expected for p,expected in allowed.items())
subprocess.run(['git','add','--',*sorted(explicit)],cwd=root,check=True)
staged=set(subprocess.check_output(['git','diff','--cached','--name-only','-z'],cwd=root).decode().split('\0'))-{''}
assert staged==explicit,staged
subprocess.run(['git','diff','--cached','--check'],cwd=root,check=True)
subprocess.run(['git','commit','-F',str(root/'.cache/archive-manifest/checkpoint-message.txt')],cwd=root,check=True)
commit=git('rev-parse','HEAD')
for p,expected in allowed.items():assert hashlib.sha256(subprocess.check_output(['git','show',commit+':'+p],cwd=root)).hexdigest()==expected
status=git('status','--porcelain');assert not status,status
result={'commit':commit,'branch':git('branch','--show-current'),'parent':git('rev-parse','HEAD^'),'status_porcelain':status,'committed_files':sorted(explicit),'source_sha':allowed,'verified70_evidence':str(evidence),'scope':'local feature checkpoint only; no main/remote/tag/rebase/merge/cherry-pick operations performed','graph_status':'pending; root will perform graph pending preflight before assigning next stage'}
(root/'.cache/archive-manifest/checkpoint-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
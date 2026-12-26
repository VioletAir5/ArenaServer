from pathlib import Path
import hashlib
import json
import subprocess

main = Path('/home/wzt/ArenaServer')
root = main / '.cache/worktrees/day35-input-capacity'
out = root / '.cache/normal-check'
previous = main / '.cache/worktrees/day35-bounded-measurement/.cache/normal-check'
parent = '93cd3bffee32f579a49082ea341495a8f037e84c'
files = ['services/gateway/app/main.cpp', 'services/gateway/include/net/LobbyClient.h', 'services/gateway/include/net/RejectionCounters.h', 'services/gateway/src/net/LobbyClient.cpp', 'services/gateway/src/net/RejectionCounters.cpp', 'services/gateway/src/net/RequestDispatcher.cpp', 'services/lobby/app/main.cpp', 'services/lobby/include/lobby/LobbyService.h', 'services/lobby/src/LobbyService.cpp', 'shared/include/rpc/Client.h', 'shared/include/rpc/Server.h', 'shared/src/rpc/Client.cpp', 'shared/src/rpc/Server.cpp', 'tests/gateway/net/MessageDispatchTest.cpp', 'tests/gateway/net/RemoteLobbyTest.cpp', 'tests/lobby/LobbyServiceTest.cpp', 'tests/shared/rpc/RpcServerTest.cpp']

def git(*args):
    return subprocess.check_output(['git', *args], cwd=root, text=True).strip()

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

pin = json.loads((out / 'latest-debug.json').read_text())
assert sha(pin['evidence']) == pin['sha256']
evidence = json.loads(Path(pin['evidence']).read_text())
assert evidence['status'] == 'passed'
assert sorted(git('diff','--name-only').splitlines()) == files
assert git('rev-parse','HEAD') == parent
assert not git('ls-files','--others','--exclude-standard')
assert not git('diff','--cached','--name-only')
pins = next(obj for key,obj in evidence.items() if isinstance(obj,dict) and all(f in obj for f in files))
assert all(pins[f] == sha(root / f) for f in files)
release_path=out/'native-release-built.json'
release=json.loads(release_path.read_text())
assert release['status']=='built_pending_source_commit' and release['parent']==parent
assert all(sha(root / f) == d for f,d in release['source_pins'].items())
assert all(sha(Path(release['view']) / f) == d for f,d in release['ELFs'].items())
assert {k:x['count'] for k,x in evidence['tests'].items()}=={
    'gateway':4,'rpc':3,'service':5,'publication-repeat-1':1,
    'publication-repeat-2':1,'publication-repeat-3':1,
}
git('diff','--check')
git('add','--',*files)
git('diff','--cached','--check')
print(git('commit','-m','Wake room input replies on durable publication'),flush=True)
head = git('rev-parse','HEAD')
assert not git('status','--porcelain')
assert all(pins[f] == sha(root / f) for f in files)
v = json.loads((previous / 'graph-preflight-bounded-input.json').read_text())
assert v['targetCommit'] == parent
prior_sha = sha(previous / 'graph-preflight-bounded.json')
assert prior_sha == '8463d9fbbb37e76f021013f33950ce356abad825d217aeba3591a4db41b92243'
changes = [{'status': status,'path': path} for status,path in (line.split('\t') for line in
    git('diff','--name-status','--no-renames',v['baselineCommit'],head).splitlines())]
v.update(targetCommit=head,priorCommit=parent,priorReportSha256=prior_sha,
         trackedClean=True, operationDescription='Incremental graph after RoomInput durable publication wake and capacity attribution',
         changedFiles=changes, freshFiles=files, ordinaryValidation=pin,
         sourcePins={item['path']:sha(root/item['path']) for item in changes
            if item['status'] != 'D' and Path(item['path']).suffix in ('.h','.cpp','.py')})
(out/'graph-preflight-input-capacity-input.json').write_text(json.dumps(v,indent=2)+'\n')
release.update(status='passed',source_commit=head,validated_debug_sha256=pin['sha256'])
assert all(sha(root / f) == d for f,d in release['source_pins'].items())
e=out/'native-release-evidence.json'
e.write_text(json.dumps(release,indent=2)+chr(10))
(out/'latest-release.json').write_text(json.dumps({'evidence':str(e),'sha256':sha(e)},indent=2)+chr(10))
print(head,flush=True)

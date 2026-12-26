from pathlib import Path
import hashlib
import json
import subprocess

main = Path('/home/wzt/ArenaServer')
root = main / '.cache/worktrees/day35-first-roster'
out = root / '.cache/normal-check'
previous = main / '.cache/worktrees/day35-match-control-batch/.cache/normal-check'
parent = '9c463a604671cd07e9bd1f2079ba9946742f6aa0'
files = [
    'services/lobby/app/main.cpp',
    'services/lobby/include/lobby/LobbyService.h',
    'services/lobby/include/lobby/RoomCoordinator.h',
    'services/lobby/src/LobbyService.cpp',
    'services/lobby/src/RoomCoordinator.cpp',
    'tests/lobby/LobbyServiceTest.cpp',
    'tests/lobby/RoomCoordinatorTest.cpp',
]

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
git('diff','--check')
git('add','--',*files)
git('diff','--cached','--check')
print(git('commit','-m','Advance first roster and wake room queries on durable publication'),flush=True)
head = git('rev-parse','HEAD')
assert not git('status','--porcelain')
assert all(pins[f] == sha(root / f) for f in files)
v = json.loads((previous / 'graph-preflight-match-input.json').read_text())
assert v['targetCommit'] == parent
prior_sha = sha(previous / 'graph-preflight-match.json')
assert prior_sha == '2eaaf658827c8055006eaa6f2863dfef0cd8edd539c29aafaf63bbccc0a49f56'
changes = [{'status': status,'path': path} for status,path in (line.split('\t') for line in
    git('diff','--name-status','--no-renames',v['baselineCommit'],head).splitlines())]
v.update(targetCommit=head,priorCommit=parent,priorReportSha256=prior_sha,
         trackedClean=True, operationDescription='Incremental graph after first-roster dispatch and durable room query wake',
         changedFiles=changes, freshFiles=files, ordinaryValidation=pin,
         sourcePins={item['path']:sha(root/item['path']) for item in changes
            if item['status'] != 'D' and Path(item['path']).suffix in ('.h','.cpp','.py')})
(out/'graph-preflight-roster-input.json').write_text(json.dumps(v,indent=2)+'\n')
print(head,flush=True)

from pathlib import Path
import hashlib
import json
import subprocess

main = Path('/home/wzt/ArenaServer')
root = main / '.cache/worktrees/day35-cutoff-index'
out = root / '.cache/normal-check'
previous = main / '.cache/worktrees/day35-bounded-measurement/.cache/normal-check'
parent = '93cd3bffee32f579a49082ea341495a8f037e84c'
files = [
    'services/lobby/app/main.cpp',
    'services/lobby/include/lobby/LobbyAuthority.h',
    'services/lobby/src/LobbyAuthority.cpp',
    'tests/lobby/LobbyAuthorityTest.cpp',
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
print(git('commit','-m','Index cutoff preparation by room and immutable registry'),flush=True)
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
         trackedClean=True, operationDescription='Incremental graph after indexing cutoff prefixes and immutable registry',
         changedFiles=changes, freshFiles=files, ordinaryValidation=pin,
         sourcePins={item['path']:sha(root/item['path']) for item in changes
            if item['status'] != 'D' and Path(item['path']).suffix in ('.h','.cpp','.py')})
(out/'graph-preflight-cutoff-index-input.json').write_text(json.dumps(v,indent=2)+'\n')
print(head,flush=True)

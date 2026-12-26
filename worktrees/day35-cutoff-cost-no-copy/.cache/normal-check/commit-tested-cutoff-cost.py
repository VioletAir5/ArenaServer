from pathlib import Path
import hashlib
import json
import subprocess

main = Path('/home/wzt/ArenaServer')
root = main / '.cache/worktrees/day35-cutoff-cost-no-copy'
out = root / '.cache/normal-check'
previous = main / '.cache/worktrees/day35-match-release/.cache/normal-check'
parent = '47465bd4fb59682affb5e3812da403e3d5316e29'
files = [
    'services/lobby/src/RoomMigration.cpp',
    'tests/lobby/RoomMigrationTest.cpp',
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
print(git('commit','-m','Size room accepts directly from validated records'),flush=True)
head = git('rev-parse','HEAD')
assert not git('status','--porcelain')
assert all(pins[f] == sha(root / f) for f in files)
v = json.loads((previous / 'graph-preflight-match-release-input.json').read_text())
assert v['targetCommit'] == parent
prior_sha = sha(previous / 'graph-preflight-match-release.json')
assert prior_sha == 'b21992e63ff961c787fb9a6e442a2eb69f199b025534ccd14b9b3da156883671'
changes = [{'status': status,'path': path} for status,path in (line.split('\t') for line in
    git('diff','--name-status','--no-renames',v['baselineCommit'],head).splitlines())]
v.update(targetCommit=head,priorCommit=parent,priorReportSha256=prior_sha,
         trackedClean=True, operationDescription='Incremental graph after immutable room acceptance cost projection',
         changedFiles=changes, freshFiles=files, ordinaryValidation=pin,
         sourcePins={item['path']:sha(root/item['path']) for item in changes
            if item['status'] != 'D' and Path(item['path']).suffix in ('.h','.cpp','.py')})
(out/'graph-preflight-cutoff-cost-input.json').write_text(json.dumps(v,indent=2)+'\n')
print(head,flush=True)

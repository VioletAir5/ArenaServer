from pathlib import Path
import hashlib
import json
import subprocess

main = Path('/home/wzt/ArenaServer')
root = main / '.cache/worktrees/day35-match-release'
out = root / '.cache/normal-check'
previous = main / '.cache/worktrees/day35-first-roster/.cache/normal-check'
parent = '3d490c579349162109fb761b37698360ad40ac92'
files = [
    'services/lobby/app/main.cpp',
    'services/lobby/include/lobby/LobbyService.h',
    'services/lobby/src/LobbyService.cpp',
    'tests/lobby/LobbyServiceTest.cpp',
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
print(git('commit','-m','Complete waiting match status on durable room release'),flush=True)
head = git('rev-parse','HEAD')
assert not git('status','--porcelain')
assert all(pins[f] == sha(root / f) for f in files)
v = json.loads((previous / 'graph-preflight-roster-input.json').read_text())
assert v['targetCommit'] == parent
prior_sha = sha(previous / 'graph-preflight-roster.json')
assert prior_sha == '478b778ef90f99d3f4c1f5f0643997d14e7bc2f0e71d95480abd6b61f483355d'
changes = [{'status': status,'path': path} for status,path in (line.split('\t') for line in
    git('diff','--name-status','--no-renames',v['baselineCommit'],head).splitlines())]
v.update(targetCommit=head,priorCommit=parent,priorReportSha256=prior_sha,
         trackedClean=True, operationDescription='Incremental graph after waiting MatchStatus durable release',
         changedFiles=changes, freshFiles=files, ordinaryValidation=pin,
         sourcePins={item['path']:sha(root/item['path']) for item in changes
            if item['status'] != 'D' and Path(item['path']).suffix in ('.h','.cpp','.py')})
(out/'graph-preflight-match-release-input.json').write_text(json.dumps(v,indent=2)+'\n')
print(head,flush=True)

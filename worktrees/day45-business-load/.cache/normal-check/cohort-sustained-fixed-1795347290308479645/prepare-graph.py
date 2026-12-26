import hashlib
import json
from pathlib import Path
import subprocess
import sys

worktree = Path.cwd()
cache = worktree / '.cache/normal-check'
out = Path(sys.argv[1]).resolve()
prior = cache / 'graph-preflight-day45-cohorts.json'
old = cache / 'graph-preflight-day45-cohorts-input.json'

def git(*args):
    return subprocess.check_output(['git', *args], text=True).strip()

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def reference(p):
    return {'path': str(p.resolve()), 'sha256': digest(p)}

def load(p):
    return json.loads(p.read_text())

report = load(out / 'verification.json')
assert report['unit']['cases'] == 11 and report['unit']['passed']
assert report['stage'] == 'fixed_clock_same_profile_retest'
assert not git('status', '--porcelain')
commit = git('rev-parse', 'HEAD')
base = load(old)
delta = git('diff', '--name-status', '--no-renames', base['baselineCommit'], commit).splitlines()
changed = []
for line in delta:
    status, path = line.split('\t', 1)
    changed.append(dict(status=status, path=path))
fresh = sorted(git('diff', '--name-only', 'HEAD^', commit).splitlines())
assert fresh == sorted(['tests/load/BusinessLoadTest.py', 'tools/load/BusinessLoad.py'])
source_pins = {row['path']: digest(worktree / row['path']) for row in changed
               if row['status'] != 'D' and Path(row['path']).suffix in ('.py', '.cpp', '.h')}
record = dict(base, targetCommit=commit, priorCommit=load(prior)['sourceCommit'],
              priorReportSha256=digest(prior), trackedClean=True, changedFiles=changed,
              freshFiles=fresh, sourcePins=source_pins,
              operationDescription='Verify monotonic deadline wait boundary under real Day45 traffic',
              ordinaryValidation=[reference(out/'unit-with-hdr.json'), reference(out/'ctest.log'),
                                  reference(out/'verification.json')])
(cache / 'graph-preflight-day45-clock-input.json').write_text(json.dumps(record, indent=2) + chr(10))
script = (cache / 'graph-preflight-day45-cohorts.mjs').read_text()
script = script.replace('graph-preflight-day45-cohorts-input.json', 'graph-preflight-day45-clock-input.json')
script = script.replace("path.join(root,'.cache/normal-check/graph-preflight-day45-cohorts.json')",
                        "path.join(root,'.cache/normal-check/graph-preflight-day45-clock.json')")
script = script.replace("path.join(main,'.cache/worktrees/day45-business-load/.cache/normal-check/graph-preflight-day45-hdr.json')",
                        "path.join(main,'.cache/worktrees/day45-business-load/.cache/normal-check/graph-preflight-day45-cohorts.json')")
(cache / 'graph-preflight-day45-clock.mjs').write_text(script)

import hashlib
import json
from pathlib import Path
import subprocess
import sys

worktree = Path.cwd()
cache = worktree / '.cache/normal-check'
out = Path(sys.argv[1]).resolve()
prior = cache / 'graph-preflight-day45-hdr.json'
old = cache / 'graph-preflight-day45-hdr-input.json'

def git(*args):
    return subprocess.check_output(['git', *args], text=True).strip()

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def reference(p):
    return {'path': str(p.resolve()), 'sha256': digest(p)}

def load(p):
    return json.loads(p.read_text())

report = load(out / 'verification.json')
assert report['unit']['cases'] == 10 and report['unit']['passed']
assert report['same_seed']['reproducible'] and report['same_seed']['cohorts_compared'] == 12
assert not git('status', '--porcelain')
commit = git('rev-parse', 'HEAD')
base = load(old)
delta = git('diff', '--name-status', '--no-renames', base['baselineCommit'], commit).splitlines()
changed = []
for line in delta:
    status, path = line.split('\t', 1)
    changed.append(dict(status=status, path=path))
fresh = sorted(git('diff', '--name-only', 'HEAD^', commit).splitlines())
assert fresh == sorted(['tests/load/BusinessLoadTest.py', 'tools/load/BusinessLoad.py',
                        'tools/load/BusinessCohortLoad.py'])
source_pins = {row['path']: digest(worktree / row['path']) for row in changed
               if row['status'] != 'D' and Path(row['path']).suffix in ('.py', '.cpp', '.h')}
record = dict(base, targetCommit=commit, priorCommit=load(prior)['sourceCommit'],
              priorReportSha256=digest(prior), trackedClean=True, changedFiles=changed,
              freshFiles=fresh, sourcePins=source_pins,
              operationDescription='Verify deterministic fixed cohort admission and Day45 business sample reconciliation',
              ordinaryValidation=[reference(out/'unit-with-hdr.json'), reference(out/'ctest.log'),
                                  reference(out/'verification.json')])
(cache / 'graph-preflight-day45-cohorts-input.json').write_text(json.dumps(record, indent=2) + '\n')
script = (cache / 'graph-preflight-day45-hdr.mjs').read_text()
script = script.replace('graph-preflight-day45.json', 'graph-preflight-day45-hdr.json')
script = script.replace("path.join(root,'.cache/normal-check/graph-preflight-day45-hdr.json')",
                        "path.join(root,'.cache/normal-check/graph-preflight-day45-cohorts.json')")
script = script.replace('graph-preflight-day45-hdr-input.json', 'graph-preflight-day45-cohorts-input.json')
(cache / 'graph-preflight-day45-cohorts.mjs').write_text(script)

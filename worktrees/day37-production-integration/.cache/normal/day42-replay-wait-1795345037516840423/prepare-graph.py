import hashlib
import json
import subprocess
from pathlib import Path

root=Path.cwd()
out=Path(__file__).resolve().parent
normal=root/'.cache/normal'
prior_name='graph-preflight-day42-room-rpc-stages'
next_name='graph-preflight-day42-replay-wait'
prior_path=normal/(prior_name+'.json')
old=json.loads(prior_path.read_bytes())
target=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
prior=old['sourceCommit']
base=old['baselineCommit']
assert target != prior and not subprocess.check_output(['git','status','--porcelain'])
def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
def difference(kind, base):
    return subprocess.check_output(['git','diff','--no-renames',kind,base,target],text=True).splitlines()
changed=[dict(status=status,path=name) for status,name in (row.split('\t',1) for row in difference('--name-status',base))]
suffixes={'.cpp','.h','.py'}
fresh=[name for name in difference('--name-only',prior) if Path(name).suffix in suffixes]
assert fresh==['tests/lobby/LobbyServiceTest.cpp','tests/lobby/ReplayArchiveStoreTest.cpp']
pins={row['path']:digest(root/row['path']) for row in changed if row['status']!='D' and Path(row['path']).suffix in suffixes}
labels=('release-candidate-ctest','o1-candidate-ctest')
for label in labels:
    assert (out/(label+'.exit')).read_text().strip()=='0'
inputs=dict(targetCommit=target,baselineCommit=base,priorCommit=prior,
    priorReportSha256=digest(prior_path),trackedClean=True,
    operationDescription='Verify Replay allocation rollback under optimization and dedicated Normal ACK owners',
    changedFiles=changed,freshFiles=fresh,config=old['retainedConfig'],sourcePins=pins,
    ordinaryValidation=[dict(path=str(out/(label+'.log')),sha256=digest(out/(label+'.log'))) for label in labels])
(normal/(next_name+'-input.json')).write_text(json.dumps(inputs,ensure_ascii=False,indent=2)+'\n')
script=(normal/(prior_name+'.mjs')).read_text()
script=script.replace('graph-preflight-day42-hot-cutoff.json','__PREVIOUS_REPORT__')
script=script.replace(prior_name,next_name).replace('__PREVIOUS_REPORT__',prior_name+'.json')
(normal/(next_name+'.mjs')).write_text(script)
print(target, fresh)

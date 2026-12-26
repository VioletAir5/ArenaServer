import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

root=Path.cwd()
out=Path(__file__).resolve().parent
ledger=Path('/home/wzt/ArenaServer/.cache/64day-progress.json')
old=ledger.read_bytes()
data=json.loads(old)
def sha(b):
    return hashlib.sha256(b).hexdigest()
def ref(p):
    return dict(path=str(p),sha256=sha(p.read_bytes()))
def read(name):
    return (out/name).read_text()
def log(name):
    return ref(out/name)
def no_tsan(text):
    return not re.search(r'(?:FATAL|WARNING): ThreadSanitizer',text)
def run(label):
    text=read(label+'.log')
    match=re.search(r'(\d+) tests failed out of (\d+)',text)
    assert match
    failed, selected=map(int, match.groups())
    assert no_tsan(text)
    status=dict(re.findall(r'^\s*\d+/\d+\s+Test\s+#\d+:\s+(\S+)[ \t]+\.+[ \t]*(\*{3}\S+|Passed)',text,re.M))
    assert len(status)==selected
    failed_names=[name for name,value in status.items() if value!='Passed']
    assert len(failed_names)==failed
    return dict(selected=selected,passed=selected-failed,failed=failed_names,report=log(label+'.log'),
                selection=log(label+'-selection.log'),runtime_tsan_diagnostics=0)
def transport(variant):
    results=[]
    for ordinal in (1,2):
        name=variant+'/round-'+str(ordinal)
        text=read(name+'.log')
        assert no_tsan(text)
        counts=[(int(checks),int(starts)) for checks,starts in
                re.findall(r'^\[PROBE-transport\] checks=(\d+) starts=(\d+)',text,re.M) if int(starts)]
        assert len(counts)==1
        checks,starts=counts[0]
        results.append(dict(checks=checks,starts=starts,checks_per_start=checks/starts,
                            report=log(name+'.log'),exit_code=int(read(name+'.exit'))))
    return results

target=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
assert target==read('source-commit').strip()
assert not subprocess.check_output(['git','status','--porcelain'])
graph_path=root/'.cache/normal/graph-preflight-day42-hot-cutoff.json'
graph=json.loads(graph_path.read_bytes())
assert graph['sourceCommit']==target and graph['baselinePreserved']
fresh=graph['freshAnalysisFiles']
assert fresh==['services/lobby/src/RoomCoordinator.cpp']
counts={}
for row in graph['analyses'].values():
    status='deleted' if row.get('deleted') else row['evidence']['status']
    counts[status]=counts.get(status,0)+1
graph_summary=dict(
    ref(graph_path),source=target,baseline=graph['baselineCommit'],status=graph['status'],
    fresh={path:graph['analyses'][path]['evidence']['status'] for path in fresh},
    counts=counts,domain='uninitialized')
observations={variant:transport(variant) for variant in ('original','candidate')}
assert max(row['checks_per_start'] for row in observations['candidate']) < min(row['checks_per_start'] for row in observations['original']) / 50
target_probe=read('target/run.log')
assert no_tsan(target_probe)
assert re.search(r'stage=run\b|stage=execute\b',target_probe) is None
blocked=[int(value) for value in re.findall(r'no_transport=(\d+)',target_probe) if int(value)]
assert len(blocked)==2 and all(value>0 for value in blocked)
runs={label:run(label) for label in ('release-focused','tsan-o1-focused','release-original-four',
                                     'tsan-o1-original-four','release-architecture')}
for label,count in [('release-focused',9),('tsan-o1-focused',9),('release-original-four',4),('release-architecture',3)]:
    assert runs[label]['selected']==count and runs[label]['passed']==count
record=dict(commit=target,branch='codex/day42-tsan-normal',baseline=(out/'baseline-source').read_text().strip(),
    scope='Avoid revisiting saturated Data transport within one Coordinator pass. Source compiled, deadlines and test selectors retained.',
    probes=observations,
    original_target_dispatch=dict(received_execute=False,saturated_target_visits=blocked,report=log('target/run.log')),
    builds={label:log(label+'-build.log') for label in ('release','tsan-o1')},
    runs=runs,graph=graph_summary)
report=out/'hot-cutoff-verification.json'
report.write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
data['day42_hot_cutoff_data_transport']=dict(record,evidence=ref(report))
data['graph_status']=(f"{graph['status']} at {target}; RoomCoordinator.cpp attempted; "
                      f"last valid {graph['baselineCommit']} preserved; domain uninitialized")
data['next']=('Find the Data-client completion bottleneck and quantifiably separate same-epoch Activate from Execute, '
              'including the physical transport retirement and the original 8 s Hot cutoff observation. '
              'Repeat full Day42 sanitizer acceptance after corrections and keep other Day35–64 gates open.')
data['last_goal_turn_classification']=('progress: traced target cutoff admission to repeatedly exhausted Data RPC transport; '
    'committed elimination of same-pass capacity churn with lower counts and verified scoped regressions; Hot assertion retained')
data['previous_ledger_sha256']=sha(old)
now=time.time_ns()
assert now>data['updated_unix_ns']
data['updated_unix_ns'],data['updated_unix']=now,now//1_000_000_000
tmp=ledger.with_name(ledger.name+'.'+str(now)+'.tmp')
with tmp.open('x',encoding='utf-8') as f:
    json.dump(data,f,ensure_ascii=False,indent=2)
    f.write('\n')
assert ledger.read_bytes()==old
os.replace(tmp,ledger)
print(report)
print(json.dumps(dict(commit=target,observations=observations,runs=runs,graph=graph_summary),ensure_ascii=False))

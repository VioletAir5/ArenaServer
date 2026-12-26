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
def classified(label):
    text=read(label+'/run.log')
    assert no_tsan(text)
    rows=[]
    for line in text.splitlines():
        if line.startswith('[PROBE-work-view] '):
            row={k:int(v) for k,v in re.findall(r'(\w+)=(\d+)',line)}
            if row['classify_cold']:
                row['classifications']=row['classify_cold']+row['classify_incremental']
                rows.append(row)
    return dict(rows=rows,report=log(label+'/run.log'),source=log(label+'/source.sha256'),
                exit_code=int(read(label+'/run.exit')))

target=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
assert target==read('source-commit').strip()
assert not subprocess.check_output(['git','status','--porcelain'])
graph_path=root/'.cache/normal/graph-preflight-day42-route-reuse.json'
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
observations={label:classified(label) for label in ('original','candidate')}
assert len(observations['original']['rows'])==1 and len(observations['candidate']['rows'])==2
assert all(row['classifications'] < observations['original']['rows'][0]['classifications'] for row in observations['candidate']['rows'])
recovered=read('durable-route.log')
assert no_tsan(recovered)
witness=re.search(r'^\[PROBE-hot-route\] (.+)$',recovered,re.M)
assert witness and 'logical=2 cursor=4 admitted_tick=3 next_seq=7' in witness[1]
assert 'inbox={5,0,0} inbox={6,2,3}' in witness[1] and 'receipt={5,5,0}' in witness[1]
runs={label:run(label) for label in ('release-focused','tsan-o1-focused','release-original-four',
                                     'tsan-o1-original-four','release-architecture')}
for label,count in [('release-focused',7),('tsan-o1-focused',7),('release-original-four',4),('release-architecture',3)]:
    assert runs[label]['selected']==count and runs[label]['passed']==count
record=dict(commit=target,branch='codex/day42-tsan-normal',baseline=read('baseline-commit').strip(),
    scope='Room Coordinator schedule WorkView refresh after same-base Worker activation. Existing test scopes retained.',
    classification_probes=observations,
    authoritative_hot_failure=dict(stage='Durably accepted input and closing tick still pending before canonical Apply',
        input_sequence=5,cutoff_sequence=6,last_applied_cursor=4,admitted_tick=3,last_applied_tick=2,
        durable_witness=witness[1],report=log('durable-route.log')),
    builds={label:log(label+'-build.log') for label in ('release','tsan-o1')},
    runs=runs,graph=graph_summary)
report=out/'route-reuse-verification.json'
report.write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
data['day42_grant_work_view_reuse']=dict(record,evidence=ref(report))
data['graph_status']=(f"{graph['status']} at {target}; RoomCoordinator.cpp attempted; "
                      f"last valid {graph['baselineCommit']} preserved; domain uninitialized")
data['next']=('Trace the exact Room cutoff in Coordinator and Worker through Execute and proposal retry, using '
              'the durable witness (input sequence 5, cutoff sequence 6, applied cursor 4). '
              'Repeat the original full Day42 sanitizer gate after further corrections. Keep the other Day35–64 gates open.')
data['last_goal_turn_classification']=('progress: committed incremental grant invalidation with lower classification work, '
    'ordinary/TSan ownership regressions pass and exact remaining Hot cutoff position verified')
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

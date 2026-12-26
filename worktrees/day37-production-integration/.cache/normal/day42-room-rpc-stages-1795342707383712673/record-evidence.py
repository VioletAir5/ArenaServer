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
def sha(value): return hashlib.sha256(value).hexdigest()
def ref(path): return dict(path=str(path),sha256=sha(path.read_bytes()))
def log(name): return ref(out/name)
def read(name): return (out/name).read_text()
def warnings(text):
    return re.findall(r'^(?:WARNING|FATAL): ThreadSanitizer.*$',text,re.M)
def phases(name):
    contents=read(name)
    result=[]
    for phase,values in re.findall(r'^\[PROBE-rpc\] phase=(\w+) (.+)$',contents,re.M):
        counters={k:int(v) for k,v in re.findall(r'(\w+)=(\d+)',values)}
        if not counters['replied']:
            continue
        counters.update(phase=phase,
                        mean_rpc_us=counters['wire_us']/counters['replied'],
                        mean_owner_wait_us=counters['owner_us']/counters['replied'])
        result.append(counters)
    return dict(report=log(name),round_trip_components=result,runtime_tsan_reports=warnings(contents))
def run(name):
    contents=read(name+'.log')
    failed,selected=map(int,re.search(r'(\d+) tests failed out of (\d+)',contents).groups())
    failed_names=re.findall(r'(?m)^\s+\d+ - (\S+) \([^)]+\)$',contents)
    assert len(failed_names)==failed
    return dict(report=log(name+'.log'),selection=log(name+'-selection.log'),
                selected=selected,passed=selected-failed,failed=failed_names,
                runtime_tsan_reports=warnings(contents))
baseline=read('baseline-source').strip()
current=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
assert current==read('source-commit').strip()
assert not subprocess.check_output(['git','status','--porcelain'])
assert data['day42_hot_cutoff_data_transport']['commit']==baseline
tracked=root/'tests/lobby/HotOfferServiceTest.cpp'
assert read('final-fixture-source.sha256').split()[0]==sha(tracked.read_bytes())
modes={
    'shared_executor':phases('phases/run.log'),
    'separate_worker_executors':phases('workers-only.log'),
    'separate_worker_and_coordinator_after_unknown_fields_startup':phases('production-placement-warm.log')}
assert [len(value['round_trip_components']) for value in modes.values()]==[4,4,6]
first_cold=read('production-placement.log')
pool_cold=read('tsan-o1-hot.log')
assert 'UnknownFieldSet::field_count() const' in first_cold and warnings(first_cold)
assert 'DescriptorPool::FindFileByName' in pool_cold and warnings(pool_cold)
protobuf=dict(
    shared_library=log('protobuf-control-libraries.txt'), first=log('production-placement.log'),
    pool_report=log('tsan-o1-hot.log'), guard_disassembly=log('protobuf-default-disassembly.txt'),
    controls={variant:[dict(report=log(f'protobuf-fast-{variant}-{i}.log'),
                            exit_code=int(read(f'protobuf-fast-{variant}-{i}.exit')))
                       for i in range(1,4)] for variant in ('cold','warm')},
    pool_control={variant:[int(read(f'protobuf-pool-{variant}-{i}.exit')) for i in range(1,4)]
                  for variant in ('cold','warm')})
assert [row['exit_code'] for row in protobuf['controls']['cold']]==[66,66,66]
assert [row['exit_code'] for row in protobuf['controls']['warm']]==[0,0,0]
labels=('release-hot','tsan-o1-hot','tsan-o1-repeat-hot','tsan-default-original-four','release-architecture')
runs={label:run('v2-'+label) for label in labels}
counts={'release-hot':6,'tsan-o1-hot':6,'tsan-o1-repeat-hot':1,'release-architecture':3}
for label,needed in counts.items():
    assert runs[label]['passed']==runs[label]['selected']==needed
    assert not runs[label]['runtime_tsan_reports']
repeat=read('v2-tsan-o1-repeat-hot.log')
assert len(re.findall(r'Test #\d+: .*Passed',repeat))==3
runs['tsan-o1-repeat-hot']['invocations']=3
graph_path=root/'.cache/normal/graph-preflight-day42-room-rpc-stages.json'
g=json.loads(graph_path.read_bytes())
assert g['sourceCommit']==current and g['baselinePreserved']
graph=dict(ref(graph_path),status=g['status'],source=current,baseline=g['baselineCommit'],
           fresh={path:g['analyses'][path]['evidence']['status'] for path in g['freshAnalysisFiles']},
           domain='uninitialized')
record=dict(commit=current,baseline=baseline,branch='codex/day42-tsan-normal',
            scope='Hot Offer live fixtures place Lobby, Coordinator, and each Room worker on separate owners. Preserve exact workload and bounds.',
            instrumented_layout_comparison=modes,protobuf_cold_controls=protobuf,runs=runs,graph=graph)
report=out/'room-rpc-stages-verification.json'
report.write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
data['day42_hot_owner_executor_fixture']=dict(record,evidence=ref(report))
data['graph_status']=(f"{graph['status']} at {current}; HotOfferServiceTest.cpp attempted; "
                      f"last valid {graph['baseline']} preserved; domain uninitialized")
data['next']=('Qualify the full normal TSan scope with the corrected production owner fixture. '
              'Keep the default unoptimized assertions and the prior Normal ACK outcome visible, '
              'then continue the remaining Day35–64 verification.')
data['last_goal_turn_classification']=('progress: measured real split owner timing, separately reproduced uninstrumented protobuf '
    'initialization warning, and committed verified production-layout Hot test fixture')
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
for name,value in runs.items():
    print(name,value['passed'],value['selected'],len(value['runtime_tsan_reports']),value['failed'])
print(graph)

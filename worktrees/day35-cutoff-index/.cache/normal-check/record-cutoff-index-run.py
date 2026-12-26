from collections import Counter
from pathlib import Path
import hashlib
import json
import subprocess
import time

main = Path('/home/wzt/ArenaServer')
work = main / '.cache/worktrees/day35-cutoff-index'
out = work / '.cache/normal-check'
ledger = main / '.cache/64day-progress.json'
prior = 'f20b123623e53164b80ec878bd7405233a0522ed2de8d9942ef855c1c36ee1b9'

def read(path):
    return json.loads(Path(path).read_text())

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def pin(path):
    return {'path': str(path), 'sha256': sha(path)}

def git(repo,*args):
    return subprocess.check_output(['git',*args],cwd=repo,text=True).strip()

assert sha(ledger)==prior
record=read(ledger)
assert record['status']=='active' and 'day35_cutoff_index' not in record
head=git(work,'rev-parse','HEAD')
parent=git(work,'rev-parse','HEAD^')
assert head=='0d125966946205538a3f59e9cc1e6722ac3c38f8'
assert parent=='93cd3bffee32f579a49082ea341495a8f037e84c'
assert not git(work,'status','--porcelain')
mirror=work.parent/'day35-capacity-plan'
assert not git(mirror,'status','--porcelain') and git(mirror,'rev-parse','HEAD')=='aaa43a105c50f80ee37a1998849819d0ce739229'
assert git(main,'rev-parse','HEAD')=='377c1e9733df4b5a85838c27843688b4912dc792'
debug=read(out/'latest-debug.json')
assert sha(debug['evidence'])==debug['sha256']
d=read(debug['evidence'])
assert d['status']=='passed' and d['parent']==parent
assert {key:x['count'] for key,x in d['tests'].items()}=={'authority':13,'service':3,'index-repeat-1':1,'index-repeat-2':1,'index-repeat-3':1}
release=read(out/'latest-release.json')
assert sha(release['evidence'])==release['sha256']
r=read(release['evidence'])
assert r['status']=='passed' and r['source_commit']==head and r['validated_debug_sha256']==debug['sha256']
g=out/'graph-preflight-cutoff-index.json';gr=read(g)
c=Counter(v['evidence']['status'] if not v.get('deleted') else 'deleted' for v in gr['analyses'].values())
assert len(gr['freshAnalysisFiles'])==4 and gr['sourceCommit']==head and gr['baselinePreserved']
gb=sha(main/'.ua/knowledge-graph.json')
assert gb==gr['preservedBefore']['.ua/knowledge-graph.json']=='d95d06aa830d6c4e31fa20cd65a57361a00aaf91ba4dbab9c5dcb89ad298eff8'
report=out/'sanitized-cutoff-index-measurement.json'
s=read(report); rr=Path(read(out/'public-candidate.json')['run'])
assert s['all_process_groups_closed'] and s['source_commit']==head
ep=rr/'evidence.json'; ap=rr/'runtime-audit-formation.json'
e=read(ep); a=read(ap)
assert e['controller_reaped'] and a['fixture_closed'] and a['all_known_owned_births_gone']
assert s['controller_evidence_sha256']==sha(ep) and s['runtime_audit_sha256']==sha(ap)
assert s['service_binary_release_sha256']==release['sha256'] and s['cutoff_index']==a['cutoff_index']
for k,v in d['source_pins'].items():
    assert sha(work/k)==v
graph={**pin(g),'target_source_commit':head,'analyzed_source_commit':gr['baselineCommit'],
       'succeeded':c['succeeded'],'failed':c['failed'],'deleted':c['deleted'],'fresh':len(gr['freshAnalysisFiles']),
       'baseline_preserved':True,'baseline_artifact_sha256':gb,
       'scope':['lobby cutoff ordered prefix','immutable registry backing, owner index and formation timings','real Runtime cutoff test']}
initial=out/'public-bounded-20261120-082604-d01f7d30'
initial_runtime=initial/'evidence.json'
initial_audit=initial/'runtime-audit-formation.json'
initial_report=initial/'sanitized-measurement.json'
assert sha(initial_runtime)=='e51169b4299c0dfde33b8b7f64cd7129b3374e2b3e736d8e39c91f3f87120a94'
assert sha(initial_audit)=='74629a7c2100f79095e4dd829e98f8ae6305f3c67089ae316cd14540106f45c0'
initial_result=read(initial_report)
assert initial_result['source_commit']==head and initial_result['all_process_groups_closed']
assert initial_result['rooms']['Playing']==958 and initial_result['outcome']['failure_kind']=='CohortError'
assert initial_result['typed_request_errors']==[{'msg':56,'code':1004,'count':4}]
assert not initial_result['normal_artifact']['present'] and not initial_result['hot_artifact']['present']
assert s['outcome']['failure_kind']=='CohortError' and s['rooms']['Playing']==730
assert s['typed_request_errors']==[{'msg':44,'code':1004,'count':2},{'msg':54,'code':1004,'count':2}]
assert not s['normal_artifact']['present'] and not s['hot_artifact']['present']
control=work.parent/'day35-bounded-measurement/.cache/cutoff-index-control'
cp=control/'sanitized-bounded-measurement-comparison.json'
control_result=read(cp)
assert control_result['source_commit']==parent and control_result['all_process_groups_closed']
control_runtime=Path(read(control/'public-candidate.json')['run'])
ce=control_runtime/'evidence.json'
ca=control_runtime/'runtime-audit-formation.json'
assert control_result['controller_evidence_sha256']==sha(ce) and control_result['runtime_audit_sha256']==sha(ca)
assert read(ce)['controller_reaped'] and read(ca)['fixture_closed'] and read(ca)['all_known_owned_births_gone']
assert control_result['service_binary_release_sha256']=='e8301ab4fa6f11cf9d9be282a27314e4ab5bae7d25b40e90a9dc3006a13435c1'
previous_report=record['day35_bounded_measurement']['sanitized_measurement']
assert sha(previous_report['path'])==previous_report['sha256']
previous_run=read(previous_report['path'])
assert previous_run['source_commit']==parent
state='locally committed, 16 ordinary focused UBSan tests plus 3 repeats, two candidate attempts and a pre-index control audited'
record['day35_cutoff_index']={
  'state':state,'commit':head,'parent':parent,'worktree':str(work),
  'tracked_clean':True,'pushed':False,'capacity_model_modified':False,
  'implementation':{'room_index':'Original prefix sorted by room identity and prior offset, archive records skipped',
                    'registry':'Weak immutable backing identity, two integer ordinal arrays and no old domain pin',
                    'index_budget':'32 KiB registry ordinal payload at 2048 entries, 12 KiB command ordinal payload at 512 entries on x86-64, plus bounded transient vectors and allocator overhead'},
  'debug_tests':pin(debug['evidence']),'authentic_release':pin(release['evidence']),
  'public_scenario':'Same 1000 normal and one hot, B256 capacity, setup 360, whole guard 460, original warm/measure/tail, non-retimed due to exact WAL ACK.',
  'runtime':pin(ep),'runtime_audit':pin(ap),'sanitized_report':pin(report),'graph':graph,
  'initial_public_attempt':{'runtime':pin(initial_runtime),'audit':pin(initial_audit),'report':pin(initial_report),
     'result':initial_result,'scope':'Cohort ended before ARM; RoomStatus timeout request ends observed.'},
  'pre_index_repeated_control':{'runtime':pin(ce),'audit':pin(ca),'report':pin(cp),'result':control_result},
  'comparative_formation':{'previous':previous_run['rooms'],'candidate':s['rooms'],
      'initial_candidate':initial_result['rooms'],'fresh_pre_index_control':control_result['rooms'],
      'scope':'Formation under matched configuration; normal SLO remains unqualified and no causal attribution from run outcomes.'},'result':s,
  'hot_source_investigation':{
      'scope':'Read-only traversal, no per-layer causal allocation from combined public error 1005',
      'findings':['Gateway dispatcher has one retained entry per pending input','Gateway Lobby client holds a physical unary operation until a receipt','Server peer sequential connection reuse cannot accept early pipelined frames','Lobby queues another bounded request before submitIngress'],
      'next_candidate':'Bounded opt-in input multiplexing with a socket strand and independent entry deadline, cancellation, ordering and receipt. Keep individual genuine Authority offer calls and charge frames and retained state to hard limits.'}}
record['latest_evidence']=str(report)
record['graph_report']=str(g)
record['graph_status']='failed/pending; strict incremental preflight preserved graph at '+gr['baselineCommit']+'; domain graph uninitialized'
record['last_goal_turn_classification']='progress'
record['native_serial_window']={'owner':'Root','session_id':None,'live_private_services':0,
  'state':'Both candidate public runs and the fresh control finished; controller, all roles, producer where started, and private PostgreSQL verified closed.'}
record['previous_ledger_sha256']=prior
record['updated_unix_ns']=time.time_ns()
record['updated_unix']=record['updated_unix_ns']/1e9
temp=ledger.with_suffix('.update.json')
assert not temp.exists()
temp.write_text(json.dumps(record,ensure_ascii=False,indent=2)+chr(10))
assert sha(ledger)==prior
temp.replace(ledger)
print(json.dumps({'ledger':str(ledger),'sha256':sha(ledger),'candidate':head,
                  'test_runs':sum(v['count'] for v in d['tests'].values()),
                  'public_scope':s['outcome'].get('phases'),'graph':dict(c)},ensure_ascii=False))

from collections import Counter
from pathlib import Path
import hashlib
import json
import subprocess
import time

base = Path('/home/wzt/ArenaServer')
work = base / '.cache/worktrees/day35-bounded-measurement'
cache = work / '.cache/normal-check'
ledger = base / '.cache/64day-progress.json'
prior = '2f93f73b45c3e46aeffdcbf8a739851ff3eb1187a76bdfeeca8caffff2119564'
parent = '47465bd4fb59682affb5e3812da403e3d5316e29'

def read(p):
    return json.loads(Path(p).read_text())
def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def pin(p):
    return {'path':str(p),'sha256':sha(p)}
def git(*a):
    return subprocess.check_output(['git',*a],cwd=work,text=True).strip()

assert sha(ledger)==prior
all_progress=read(ledger)
assert all_progress['status']=='active'
head=git('rev-parse','HEAD')
assert git('rev-parse','HEAD^')==parent and not git('status','--porcelain')
tests=cache/'controller-tests.json'
t=read(tests)
assert t['status']=='passed' and t['source_commit']==head and t['normal_pure_tests']==17
graph=cache/'graph-preflight-bounded.json'
g=read(graph)
assert g['sourceCommit']==head and g['baselinePreserved']
assert sha(base/'.ua/knowledge-graph.json')==g['preservedBefore']['.ua/knowledge-graph.json']
counts=Counter('deleted' if x.get('deleted') else x['evidence']['status'] for x in g['analyses'].values())
gf={'path':str(graph),'sha256':sha(graph),'target_source_commit':head,'analyzed_source_commit':g['baselineCommit'],
    **counts,'fresh':len(g['freshAnalysisFiles']),'baseline_preserved':True,
    'scope':['Day35 normal measurement controller','bounded fixture disk reporting and ownership tests'],
    'baseline_artifact_sha256':g['preservedBefore']['.ua/knowledge-graph.json']}
v=read(cache/'public-candidate.json')
rp=cache/'sanitized-bounded-measurement-comparison.json'
r=read(rp)
assert r['source_commit']==head and r['all_process_groups_closed']
current=Path(v['run'])
a=current/'runtime-audit-formation.json'
e=current/'evidence.json'
assert sha(a)==r['runtime_audit_sha256'] and sha(e)==r['controller_evidence_sha256']
out=r['outcome']; n=r['normal_artifact']; h=r['hot_artifact']
if out['full_day35_acceptance']:
    next_step='Audit every original qualitative, quantitative, and observer-memory gate directly before considering Day35 complete.'
elif h.get('present') and 'public-hot' in out['phases']:
    next_step=('Separate the actual offered/confirmed authority rate from the hot producer and gateway throughput, and required due/ACK completeness from observed NORMAL work. '
               'Use the sealed attempt to choose the first measured bottleneck. No setup, duration, sample, or heap threshold substitute.')
elif n.get('present') and 'single-arm' in out['phases']:
    next_step='Use sealed live warm status and the final NORMAL report to audit exact T0 readiness and pending durable cutoff pressure, then validate the unchanged 60-second gates.'
else:
    next_step='Correlate the first normal business or sealed fixture setup failure. Keep the full 1001 public room cohort, original measurement and independent original gate.'
entry={
 'state':'locally committed, 17 pure orchestration/codec tests passed, actual six-role measurement closed',
 'commit':head,'service_binary_commit':parent,'worktree':str(work),'controller_tests':pin(tests),
 'scenario':'bounded setup 360s, combined limit 460s, original 300s mode preserved; B256 same exact service binary config',
 'run':pin(e),'runtime_audit':pin(a),'sanitized_measurement':pin(rp),'graph':gf,
 'result':out,'phase_counts':r['rooms'],'request_errors':r['typed_request_errors'],
 'normal_artifact':n,'hot_artifact':h,'gateway_connections':r['connection'],'rss_bytes':r['sampled_peak_rss_bytes'],
 'all_owned_processes_closed':True,'original_hard_evaluation':{
   'normal':1000,'hot':1,'actual_offered_hot_messages_per_second':100000,
   'original_window_seconds':60,'sample_count':1200000,'p99_due_to_durable_ack_max_ms':10,
   'observer_memory_upper_bytes':2097152,'per_round_budget_error_max_messages':1},
}
all_progress['day35_bounded_measurement']=entry
all_progress['last_goal_turn_classification']='progress'
all_progress['graph_report']=str(graph)
all_progress['graph_evidence']=gf
all_progress['graph_status']=g['status']+'; preserved '+g['baselineCommit']+'; domain graph uninitialized'
all_progress['native_serial_window']={'owner':'Root','session_id':None,'live_private_services':0,
 'state':'Bounded setup public run finished; roles, producer where present, controller and private PostgreSQL verified closed.'}
all_progress['next_source_investigation']=next_step
all_progress['next']='Continue original Notion Day35 gates under normal acceptance. '+next_step
all_progress['updated_unix_ns']=time.time_ns();all_progress['updated_unix']=all_progress['updated_unix_ns']/1e9
all_progress['previous_ledger_sha256']=prior
temp=ledger.with_suffix('.update.json');assert not temp.exists()
with temp.open('x') as f:f.write(json.dumps(all_progress,ensure_ascii=False,indent=2)+chr(10))
assert sha(ledger)==prior
temp.replace(ledger)
print(json.dumps({'ledger_sha256':sha(ledger),'graph':gf,'summary':pin(rp),'next_scope':next_step},ensure_ascii=False,indent=2))

from collections import Counter
from pathlib import Path
import hashlib
import json
import subprocess
import time

main=Path('/home/wzt/ArenaServer')
work=main/'.cache/worktrees/day35-input-capacity'
out=work/'.cache/normal-check'
ledger=main/'.cache/64day-progress.json'
prior='5876a941c7ac43a64050646082c9ddbda51d200b364bd8518ddc3adf8308a94f'
def read(p):
    return json.loads(Path(p).read_text())
def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def pin(p):
    return {'path':str(p),'sha256':sha(p)}
def git(cwd,*args):
    return subprocess.check_output(['git',*args],cwd=cwd,text=True).strip()
assert sha(ledger)==prior
data=read(ledger)
assert data['status']=='active' and 'day35_input_capacity' not in data
head=git(work,'rev-parse','HEAD')
parent=git(work,'rev-parse','HEAD^')
assert head=='d349d60e3abc203b8dc75f26e02305bcf7c1f9de'
assert parent=='93cd3bffee32f579a49082ea341495a8f037e84c'
assert not git(work,'status','--porcelain')
assert not git(main,'status','--porcelain','-uno')
mirror=work.parent/'day35-capacity-plan'
assert not git(mirror,'status','--porcelain') and git(mirror,'rev-parse','HEAD')=='aaa43a105c50f80ee37a1998849819d0ce739229'
debug=read(out/'latest-debug.json')
assert sha(debug['evidence'])==debug['sha256']=='2025920824dcab3506af88d90703735a8b8f4f091162b312a13f484b051d2f07'
d=read(debug['evidence'])
assert d['status']=='passed' and d['parent']==parent
assert all(sha(work/f)==h for f,h in d['source_pins'].items())
assert {k:v['count'] for k,v in d['tests'].items()}=={
    'gateway':4,'rpc':3,'service':5,'publication-repeat-1':1,
    'publication-repeat-2':1,'publication-repeat-3':1,
}
rp=read(out/'latest-release.json')
assert sha(rp['evidence'])==rp['sha256']
r=read(rp['evidence'])
assert r['status']=='passed' and r['source_commit']==head and r['validated_debug_sha256']==debug['sha256']
assert all(sha(Path(r['view'])/f)==h for f,h in r['ELFs'].items())
g=out/'graph-preflight-input-capacity.json';gr=read(g)
c=Counter(v['evidence']['status'] if not v.get('deleted') else 'deleted' for v in gr['analyses'].values())
assert c=={'succeeded':121,'failed':35,'deleted':3}
assert gr['sourceCommit']==head and gr['baselinePreserved'] and len(gr['freshAnalysisFiles'])==17
graph_sha=sha(main/'.ua/knowledge-graph.json')
assert graph_sha==gr['preservedBefore']['.ua/knowledge-graph.json']=='d95d06aa830d6c4e31fa20cd65a57361a00aaf91ba4dbab9c5dcb89ad298eff8'
report=out/'sanitized-input-capacity-measurement.json'
s=read(report); fixture=read(out/'public-candidate.json'); rr=Path(fixture['run'])
assert s['all_process_groups_closed'] and s['source_commit']==head
ep=rr/'evidence.json'; ap=rr/'runtime-audit-formation.json'
e=read(ep); a=read(ap)
assert e['controller_reaped'] and a['fixture_closed'] and a['all_known_owned_births_gone']
assert s['controller_evidence_sha256']==sha(ep) and s['runtime_audit_sha256']==sha(ap)
assert s['service_binary_release_sha256']==rp['sha256']
assert s['room_input_admission']==a['room_input_admission']
control=data['day35_cutoff_index']['pre_index_repeated_control']
assert sha(control['report']['path'])==control['report']['sha256']
ref=read(control['report']['path'])
assert ref['source_commit']==parent and ref['all_process_groups_closed']
initial=out/'public-input-capacity-20261120-090509-28f7d989'
initial_runtime=initial/'evidence.json'
initial_report=initial/'sanitized-measurement.json'
assert sha(initial_runtime)=='cbcc1ca4e0c39ac64238c779e91b1c7529dcaf301c5f0ee7f5bd5f56157cd657'
assert sha(initial_report)=='9949dbb163c047ef822a97d4fbc0a731e38e9eba591d804202c680c0c726177b'
initial_result=read(initial_report)
assert initial_result['source_commit']==head and initial_result['all_process_groups_closed']
assert initial_result['rooms']['Playing']==758 and initial_result['typed_request_errors']==[{'msg':54,'code':1004,'count':2}]
assert not initial_result['normal_artifact']['present'] and not initial_result['hot_artifact']['present']
supplement=out/'ordinary-public-journey-result.json'
if supplement.exists():
    ext=read(supplement)
    assert ext['source_commit']==head and ext['release_evidence_sha256']==rp['sha256']
    assert ext['postgres_cleaned'] and ext['forced_kills']==0 and ext['all_owned_services_exit_zero']
    assert ext['actual_inputs_applied']==6 and ext['inputs_replied_by_durable_publication']>0
assert sha(report)=='f4b4bc2b2aa47b3fb2581458e72958e59ace148b0d2faed630d461168509d051'
assert sha(supplement)=='c3cb07e5aea4ac0a2a3d8f44b959344a3329b2788961873080c586b9b11bbc83'
assert s['rooms']['Playing']==1001 and not s['outcome']['full_day35_acceptance']
gw=s['room_input_admission']['gateway']
lb=s['room_input_admission']['lobby']
overload=sum(x['count'] for x in s['typed_request_errors'] if x['msg']==50 and x['code']==1005)
assert overload==541720==gw['pending_limit']+gw['rpc_admission_overloaded']+gw['rpc_completion_overloaded']
assert gw=={'pending_limit':812,'rpc_admission_overloaded':536456,'rpc_completion_overloaded':4452,
            'rpc_physical_connection_overloaded':0}
assert lb=={'service_overloaded':0,'rpc_active_overloaded':0,'inputs_on_publication':29}
assert s['hot_artifact']['confirmed_in_window']==5121 and s['normal_artifact']['status_seen']==0
attribution={'public_overload_replies':overload,'sum_of_gateway_branch_counts':overload,
             'gateway_native_admission_share_of_overloads':gw['rpc_admission_overloaded']/overload,
             'scope':'Process-level equality in this run; generic native physical and server active counters all zero.'}
rule='Exact per-process shutdown values; public completion code may be suppressed by cancellation; generic native client physical and server job caps are all-method counters.'
data['day35_input_capacity']={
    'status':'local implementation and normal focused tests passed; formal Day35 load result below',
    'commit':head,'parent':parent,'pushed':False,'path':str(work),
    'source_scope':['Input publication on durable receipt', 'RoomInput admission provenance and all-method native physical capacity counters'],
    'new_allocations':'Reuse existing maxJobs-bounded weak publication index for Input jobs; counters are fixed atomics; no new queues, timers, native limits or report layout changes.',
    'debug_tests':pin(debug['evidence']),'release':pin(rp['evidence']),
    'runtime':pin(ep),'runtime_audit':pin(ap),'sanitized_report':pin(report),
    'observed_counts':s['room_input_admission'],'count_scope':rule,'overload_attribution':attribution,'result':s,
    'initial_public_attempt':{'runtime':pin(initial_runtime),'report':pin(initial_report),'result':initial_result},
    'supplemental_normal_journey':{**pin(supplement),'result':ext} if supplement.exists() else None,

    'formal_scope':{'ordinary_rooms':1000,'hot_rooms':1,'window_seconds':60,'hot_offers_per_second':100000,
                   'expected_ack_samples':1200000,'p99_due_to_durable_ack_max_ms':10,'observer_memory_upper_bytes':2097152},
    'prior_matched_control':control['report'],
    'control_comparison':{'control_rooms':ref['rooms'],'control_hot':ref['hot_artifact'],'control_normal':ref['normal_artifact'],
                          'scope':'Matched scheduling and fixture limits; new build from current exact source with full native link. Single candidate run.'},
    'source_followups':{
        'hot':'Gateway native Client::call admission accounts for 99.03% of observed 1005 totals, with all-method connection and server-active caps at zero. Concentrate on decoupling per-entry RPC deadline/durable completion from retained physical calls with bounded multiplexing and exact submitIngress accounting. Log aggregation is an independent CPU candidate.',
        'normal':'Authority and Coordinator are nested on one parent Service strand. Extra io_context workers alone only separate independent inbound transport. Isolating Coordinator requires retained explicit owner handoffs, joined event threads and stack bounds.'},
    'graph':{**pin(g),'status':gr['status'],'analyzed_source_commit':gr['baselineCommit'],
             'target_source_commit':head,'counts':dict(c),'baseline_preserved':True,
             'scope':['gateway input admission','shared rpc physical caps','lobby committed input reply']}
}
data['latest_evidence']=str(report)
data['graph_report']=str(g)
data['graph_status']='failed/pending; strict incremental preflight preserved graph at '+gr['baselineCommit']+'; domain graph uninitialized'
data['last_goal_turn_classification']='progress'
data['native_serial_window']={'owner':'Root','session_id':None,'live_private_services':0,
    'state':'Both RoomInput publication attempts finished; controller, all roles, producer if started and private PostgreSQL verified closed.'}
data['previous_ledger_sha256']=prior
data['updated_unix_ns']=time.time_ns()
data['updated_unix']=data['updated_unix_ns']/1e9
tmp=ledger.with_suffix('.update.json')
assert not tmp.exists()
tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False)+chr(10))
assert sha(ledger)==prior
tmp.replace(ledger)
print(json.dumps({'ledger':str(ledger),'sha256':sha(ledger),'commit':head,'report':pin(report),
                  'playing':s['rooms'].get('Playing',0),'ack':s['normal_artifact'].get('status_seen'),
                  'hot':s['hot_artifact'].get('confirmed_in_window'),'admission':s['room_input_admission']},ensure_ascii=False))

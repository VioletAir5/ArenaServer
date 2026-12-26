from pathlib import Path
from collections import Counter
import hashlib
import json
import subprocess
import time

main=Path('/home/wzt/ArenaServer')
work=main/'.cache/worktrees/day35-multiplex-live'
out=work/'.cache/normal-check'
ledger=main/'.cache/64day-progress.json'
def read(p):return json.loads(Path(p).read_text())
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def pin(p):return {'path':str(p),'sha256':sha(p)}
def git(repo,*a):return subprocess.check_output(['git',*a],cwd=repo,text=True).strip()
prior='f1e0d25c7438cc26ea671772a3a5bed99c330f51b3a96dbdb2c9a6520e2ba7db'
assert sha(ledger)==prior
record=read(ledger)
assert record['status']=='active' and record['latest_verified_slice']==34
assert 'day35_production_room_input_mux' not in record
head=git(work,'rev-parse','HEAD');parent=git(work,'rev-parse','HEAD^')
assert head=='5165b993638c56f4e330afdc06060e2e547d020b'
assert parent==record['day35_native_multiplex_rpc']['commit']=='65995ee778db1bbb51ae25a3df292e403c434d25'
assert not git(work,'status','--porcelain') and not git(main,'status','--porcelain','-uno')
qp=read(out/'latest-debug.json');rp=read(out/'latest-release.json')
assert sha(qp['evidence'])==qp['sha256']=='f4b1fbb9bbcbd7613d0b438d4d3db89099abe2eddddb0bdb3f29423fcb35c5f5'
assert sha(rp['evidence'])==rp['sha256']=='b57be3649a05fdc6a2f19a7bee860e6f07f99acf6461fbd1b716c25b51f56f34'
q,r=read(qp['evidence']),read(rp['evidence'])
assert r['source_commit']==head and r['verified_normal_tests']==qp and q['parent']==parent
assert q['status']==r['status']=='passed'
counts={k:v['count'] for k,v in q['cases'].items()}
assert counts=={'mux':9,'lobby':4,'gateway':9,'fixture':9}
assert all(sha(work/f)==h for f,h in r['source_pins'].items())
assert all(sha(Path(r['view'])/f)==h for f,h in r['ELFs'].items())
dp=out/'ordinary-production-mux-result.json';journey=read(dp)
assert journey['source_commit']==head and journey['release_evidence_sha256']==rp['sha256']
assert journey['gateway_mux']['admitted']==journey['gateway_mux']['replies']==journey['lobby_mux']['completed']==6
assert journey['lobby_mux']['active']==journey['gateway_mux']['inflight']==0
assert journey['settled_in_postgresql'] and journey['postgres_cleaned'] and journey['all_owned_services_exit_zero']
assert journey['forced_kills']==0
gp=out/'graph-preflight-multiplex-live.json';g=read(gp)
graph_count=Counter(x['evidence']['status'] if not x.get('deleted') else 'deleted' for x in g['analyses'].values())
assert g['sourceCommit']==head and g['baselinePreserved']
assert graph_count=={'succeeded':134,'failed':39,'deleted':3}
assert sha(main/'.ua/knowledge-graph.json')==g['preservedBefore']['.ua/knowledge-graph.json']=='d95d06aa830d6c4e31fa20cd65a57361a00aaf91ba4dbab9c5dcb89ad298eff8'
report=out/'sanitized-production-mux-measurement.json'
assert sha(report)=='72e60e3bdd728f05504f304f9221f80fa2805984054bf5ce0b10b8a796ca97e2'
result=read(report)
pointer=read(out/'public-candidate.json')
run=Path(pointer['run'])
evp=run/'evidence.json'; auditp=run/'runtime-audit-formation.json'
assert sha(evp)=='b6a83b6c5e0b5cbb0f5ea84480322a7d8fcc78ae2d0f86fa6254b68e857029d7'
ev,audit=read(evp),read(auditp)
assert result['source_commit']==head and result['all_process_groups_closed']
assert result['controller_evidence_sha256']==sha(evp) and result['runtime_audit_sha256']==sha(auditp)
assert ev['controller_reaped'] and audit['all_known_owned_births_gone'] and audit['fixture_closed']
assert result['service_binary_release_sha256']==rp['sha256']
gm=result['room_input_mux']['gateway'];lm=result['room_input_mux']['lobby']
assert gm==audit['room_input_mux']['gateway'] and lm==audit['room_input_mux']['lobby']
assert gm['window']==64 and gm['enabled'] and gm['stopped'] and lm['stopped']
assert lm['active']==gm['inflight']==gm['connector_pending']==result['connection']['active']==0
assert not subprocess.run(['pgrep','-af','[P]ublicFairnessController.py|[a]rena_public_hot_producer|[A]renaLobby|[d]35-public-(fb5d083a|cb0fca42)'],stdout=subprocess.PIPE,text=True).stdout
first=out/'public-production-mux-20261120-102654-fb5d083a'
first_report=first/'sanitized-measurement.json'
first_evidence=first/'evidence.json'
assert sha(first_evidence)=='148c134501849cc1666bc903e6f914d47758e40c8b3b45a6dd71f0b895193944'
assert sha(first_report)=='655b29d5d013f3ab62ffdd0a36fc6d83b036c87b88ae3c56f721211b7fdd1e81'
first_value=read(first_report)
assert first_value['source_commit']==head and first_value['all_process_groups_closed']
assert first_value['rooms']['Playing']==934
assert first_value['typed_request_errors']==[{'msg':54,'code':1004,'count':2}]
assert first_value['outcome']['failure_kind']=='CohortError'
assert not first_value['normal_artifact']['present'] and not first_value['hot_artifact']['present']
ref=record['day35_input_capacity']['sanitized_report']
assert sha(ref['path'])==ref['sha256']
comparison=read(ref['path'])
assert comparison['all_process_groups_closed']
graph={**pin(gp),'status':g['status'],'target_source_commit':head,'analyzed_source_commit':g['baselineCommit'],
       'scope':['gateway RoomInput route and lifecycle','Lobby private listener and peer partition',
                 'RPC frame watchdog','role-scoped launcher and fixtures'],
       'file_counts':dict(graph_count),'baseline_preserved':True,'domain':'uninitialized'}
stage='Production RoomInput mux observed in private six-process ordinary journey and fixed-window Day35 candidate'
record['day35_production_room_input_mux']={
    'status':stage,'commit':head,'parent':parent,'branch':git(work,'branch','--show-current'),
    'worktree':str(work),'pushed':False,'normal_release_tests':qp,'release':rp,
    'real_two_bot_journey':{**pin(dp),'result':journey},
    'first_attempt':{'report':pin(first_report),'controller':pin(first_evidence),'result':first_value},
    'formal_candidate':{'controller':pin(evp),'runtime_audit':pin(auditp),'report':pin(report),'result':result},
    'matched_previous_config_without_mux':{'report':ref,'result':comparison},
    'cap_decision':'Dedicated window taken from original Gateway business and Lobby active caps. One peer taken from Lobby native peers. One private listener and one session including any retirement. Fixed outbound frame bytes and first-byte/active-write deadlines.',
    'observability_gap':'Per-RPC structured diagnostics for the multiplexed client are not emitted through unary Client diagnostics; this route has fixed shutdown counts and the independent Authority audit.',
    'next_source_investigation':'Trace producer read/send ordering and initial wake lag while preserving fixed original due times. Trace the Authority completion dispositions for 64 offered inputs and zero WAL admissions. Recheck ordinary durable ACK capacity independently.',
    'graph':graph}
record['latest_evidence']=str(report)
record['graph_report']=str(gp)
record['graph_status']='failed/pending; strict incremental preflight preserved graph at '+g['baselineCommit']+'; domain graph uninitialized'
record['last_goal_turn_classification']='progress'
record['native_serial_window']={'owner':'Root','session_id':None,'live_private_services':0,
    'state':'Production two-bot and fixed-window process tree closed; role, controller, producer when present and private PostgreSQL verified.'}
record['previous_ledger_sha256']=prior
record['updated_unix_ns']=time.time_ns()
record['updated_unix']=record['updated_unix_ns']/1e9
temp=ledger.with_suffix('.update.json')
assert not temp.exists()
temp.write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
assert sha(ledger)==prior
temp.replace(ledger)
print(json.dumps({'ledger':str(ledger),'sha256':sha(ledger),'commit':head,'tests':counts,
    'playing':result['rooms'].get('Playing'),'normal':result['normal_artifact'].get('status_seen'),
    'hot':result['hot_artifact'].get('confirmed_in_window'),'gateway_mux':gm,'lobby_mux':lm},ensure_ascii=False))

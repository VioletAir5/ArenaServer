from pathlib import Path
from collections import Counter
import hashlib
import json
import subprocess
import time

main=Path('/home/wzt/ArenaServer')
work=main/'.cache/worktrees/day35-multiplex-rpc'
out=work/'.cache/normal-check'
ledger=main/'.cache/64day-progress.json'
def read(p):return json.loads(Path(p).read_text())
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def pin(p):return {'path':str(p),'sha256':sha(p)}
def git(repo,*a):return subprocess.check_output(['git',*a],cwd=repo,text=True).strip()
prior='d4dca7710e50d8ce3d99aaad1446d814a6435eff1ce70293e82b9a74a4500c59'
assert sha(ledger)==prior
state=read(ledger)
assert state['status']=='active' and state['latest_verified_slice']==34
assert 'day35_native_multiplex_rpc' not in state
head=git(work,'rev-parse','HEAD');parent=git(work,'rev-parse','HEAD^')
assert head=='65995ee778db1bbb51ae25a3df292e403c434d25'
assert parent==state['day35_multiplex_transport']['commit']=='9dc3e902e68ec01fbd602d79d28a2cc087cf5041'
assert not git(work,'status','--porcelain') and not git(main,'status','--porcelain','-uno')
dp=read(out/'latest-debug.json');ap=read(out/'latest-asan.json')
assert sha(dp['evidence'])==dp['sha256']=='9288d793ffc2e6a350140f9c7449bd4d34f97ec90606091322c2d11ac38884aa'
assert sha(ap['evidence'])==ap['sha256']=='5eec2edcb5c223c81dca052c6898009855987db537010ff07f1d70d1c2958b9a'
d=read(dp['evidence']);a=read(ap['evidence'])
assert a['status']==d['status']=='passed' and d['source_pins']==a['source_pins']
assert d['parent']==a['parent']==parent
assert all(sha(work/f)==h for f,h in d['source_pins'].items())
assert {k:v['count'] for k,v in d['cases'].items()}=={'mux':9,'server':5,'client':1,'lobby':4}
assert {k:v['count'] for k,v in a['cases'].items()}=={'mux':9,'lobby':1} and a['leak_detection']
repeat=out/'ordinary-repeats.json'
assert sha(repeat)=='b446cb571ef74ff35a02d09176866aee5d4c0e61ed1a6c262be92a64dd052a3c'
repetitions=read(repeat)
assert repetitions['base']==dp and repetitions['status']=='passed'
assert all(sha(x['log'])==x['sha256'] for x in repetitions['repeats'])
gpath=out/'graph-preflight-multiplex-rpc.json'
g=read(gpath)
counts=Counter(x['evidence']['status'] if not x.get('deleted') else 'deleted' for x in g['analyses'].values())
assert g['sourceCommit']==head and g['baselinePreserved'] and len(g['freshAnalysisFiles'])==17
assert counts=={'succeeded':132,'failed':39,'deleted':3}
assert sha(main/'.ua/knowledge-graph.json')==g['preservedBefore']['.ua/knowledge-graph.json']=='d95d06aa830d6c4e31fa20cd65a57361a00aaf91ba4dbab9c5dcb89ad298eff8'
metric_paths=(out/'native-echo-capacity/evidence.json',out/'native-echo-window64/evidence.json')
assert sha(metric_paths[0])=='4485c44194a2850c0c99477e35ae9ba828a11246961c0f6ef1da612bab054746'
bench=[read(p) for p in metric_paths]
assert bench[1]['independent_baseline_sha256']==sha(metric_paths[0])
assert bench[0]['shared_archive_sha256']==bench[1]['shared_archive_sha256']
assert [x['window'] for x in bench]==[960,64]
assert all(x['source_commit']==head and x['scope']==bench[0]['scope'] for x in bench)
assert all(x['metrics']['drained'] and x['metrics']['client_active']==x['metrics']['server_active']==0 for x in bench)
assert all(x['metrics']['attempted']==x['metrics']['completed_ok']+x['metrics']['sync_rejected']+x['metrics']['async_error']
           for x in bench)
assert not subprocess.run(['pgrep','-af','[P]ublicFairnessController.py|[a]rena_public_hot_producer|[A]renaLobby|[a]rena_rpc_multiplex_tests|[n]ative-echo-(window64|capacity)/echo'],stdout=subprocess.PIPE,text=True).stdout
graph={**pin(gpath),'status':g['status'],'target_source_commit':head,'analyzed_source_commit':g['baselineCommit'],
    'scope':['RPC request qualification, native logical calls and physical loans','Lobby execute route and real durable input tests'],
    'file_counts':dict(counts),'baseline_preserved':True,'domain':'uninitialized'}
state['day35_native_multiplex_rpc']={
    'status':'Authenticated connected request/response/cancel lifecycle and real Lobby domain path verified',
    'commit':head,'parent':parent,'worktree':str(work),'branch':git(work,'branch','--show-current'),'pushed':False,
    'ordinary_ubsan':dp,'ordinary_asan_ubsan_leaks':ap,'repeat_evidence':pin(repeat),
    'native_echo':[{'report':pin(p),'window':x['window'],'scope':x['scope'],'metrics':x['metrics']}
                   for p,x in zip(metric_paths,bench)],
    'real_lobby':'Two player inputs authenticated over one native mux TCP socket, reuse exact production unary execute handler, and verify room identity/incarnation, applied sequence and newer durable published revision for both.',
    'transport_gate':'Server physical loan survives real completion, timer and response-write tails. Canceled/expired client IDs consume bounded capacity until the peer terminal reply or channel drain.',
    'remaining':['production Gateway input selector and Lobby accept/session management',
        'shared total admission and memory budget across unary and mux, bounded frame phase deadline needed at production edge',
        'original 1000 ordinary + HOT run, final ACK P99 and observer memory criterion','remaining Notion days'],
    'graph':graph}
state['latest_evidence']=dp['evidence']
state['graph_report']=str(gpath)
state['graph_status']='failed/pending; strict incremental preflight preserved graph at '+g['baselineCommit']+'; domain graph uninitialized'
state['last_goal_turn_classification']='progress'
state['native_serial_window']={'owner':'Root','session_id':None,'live_private_services':0,
    'state':'Native multiplex tests, real in-process Lobby fixture, sanitizer repeats and standalone authenticated echo drained.'}
state['next_source_investigation']='On the same Release library and one authenticated TCP socket, echo window 64 gave 12,932/s at 5.765ms P99, while window 960 gave 4,953/s at 209.428ms. Higher concurrency harmed this synthetic workload; it does not identify a function or certify the business SLO. Address per-admission active table scans and per-frame I/O work, and integrate/configure the production Gateway-to-Lobby path within total budgets.'
state['previous_ledger_sha256']=prior
state['updated_unix_ns']=time.time_ns()
state['updated_unix']=state['updated_unix_ns']/1e9
temp=ledger.with_suffix('.update.json')
assert not temp.exists()
temp.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n')
assert sha(ledger)==prior
temp.replace(ledger)
print(json.dumps({'ledger':str(ledger),'sha256':sha(ledger),'commit':head,'graph':dict(counts),
    'echo_per_second':[x['metrics']['echo_per_second'] for x in bench]},ensure_ascii=False))

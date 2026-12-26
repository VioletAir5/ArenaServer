from collections import Counter
from pathlib import Path
import hashlib
import json
import re
import subprocess
import time

main = Path('/home/wzt/ArenaServer')
root = main / '.cache/worktrees/day35-first-roster'
out = root / '.cache/normal-check'
ledger = main / '.cache/64day-progress.json'
prior = main / '.cache/worktrees/day35-match-control-batch/.cache/normal-check/public-20261120-055819-1d5906f9/runtime-audit-formation.json'
parent = '9c463a604671cd07e9bd1f2079ba9946742f6aa0'
expected_ledger = '2eff58a6e32a61839fa8e0771867b5745b892ff1ca3c787fe21da31ca293cf23'

def read(path):
    return json.loads(Path(path).read_text())

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def git(*args):
    return subprocess.check_output(['git',*args],cwd=root,text=True).strip()

def pin(path):
    return {'evidence':str(path),'sha256':sha(path)}

def get_audit_failure(audit):
    return {
        {'44':'MatchStatus','54':'RoomReady','56':'RoomStatus'}.get(str(x['msg']),str(x['msg']))+':'+str(x['code']):x['count']
        for x in audit['public_requests'] if x['code']
    }

def peak_rss(path):
    samples = read(path)['samples']
    result = {}
    for sample in samples:
        for role,data in sample['roles'].items():
            result[role] = max(result.get(role,0),data['rss_bytes'])
    return result

assert sha(ledger) == expected_ledger
progress = read(ledger)
assert progress['status'] == 'active'
assert progress['day35_match_control_batch']['commit'] == parent
assert sha(prior) == 'eda70570d11e6b5bd4b638c65f2f3b090a0b859e6d690b2c93ac6e02524754d3'
prev = read(prior)
head = git('rev-parse','HEAD')
assert git('rev-parse','HEAD^') == parent and not git('status','--porcelain')
debug = read(out/'latest-debug.json')
release = read(out/'latest-release.json')
assert all(sha(p['evidence']) == p['sha256'] and read(p['evidence'])['status'] == 'passed' for p in (debug,release))
assert sum(t['count'] for t in read(debug['evidence'])['tests'].values()) == 17
g = out/'graph-preflight-roster.json'
graph = read(g)
counts = Counter('deleted' if x.get('deleted') else x['evidence']['status'] for x in graph['analyses'].values())
assert graph['sourceCommit'] == head and graph['baselinePreserved']
assert sha(main/'.ua/knowledge-graph.json') == graph['preservedBefore']['.ua/knowledge-graph.json']
graph_record = {'path':str(g),'sha256':sha(g),'target_source_commit':head,
    'analyzed_source_commit':graph['baselineCommit'],**counts,'fresh':len(graph['freshAnalysisFiles']),
    'baseline_preserved':True,'scope':['Lobby publication waiter index and query authorization','Room Coordinator first-roster dispatch','ordinary regression tests'],
    'baseline_artifact_sha256':graph['preservedBefore']['.ua/knowledge-graph.json']}
c = read(out/'public-candidate.json')
run = Path(c['run'])
a = run/'runtime-audit-formation.json'
e = run/'evidence.json'
audit,record = read(a),read(e)
assert record['source_commit'] == head and audit['evidence_sha256'] == sha(e)
assert audit['all_known_owned_births_gone'] and audit['fixture_closed'] and record['controller_reaped']
assert not audit['public_result']['cleanup_errors']
sample = record['external_process_samples']
assert sha(sample['path']) == sample['sha256']
rss = peak_rss(sample['path'])
assert len(rss)>=6
phases = audit['phase_counts']
result = audit['public_result']
metrics = {name:audit['formation_timing'][name] for name in
    ('data_bytes','data_bytes_peak','data_byte_rejected','ready_dispatch_advances','first_roster_dispatch_advances','room_queries_on_publication')}
failures = get_audit_failure(audit)
connection = {k:int(n) for k,n in re.findall(r'(\w+)=(\d+)',audit['gateway_admission'])}
complete = result['full_day35_acceptance']
requirement = {
 'ordinary_rooms':1000, 'hot_rooms':1, 'actual_public_msgs_per_sec':100000,
 'observer_increment_max_bytes':2097152, 'window_seconds':60,
 'main_samples':1200000, 'tick_hz':20, 'final_durable_ack_p99_ms_max':10,
}
comparison = {'baseline':pin(prior),'phase_before':prev['phase_counts'],'phase_now':phases,
              'failures_before':get_audit_failure(prev),'failures_now':failures}
if complete:
    investigation = 'Review the raw qualification records for every original public, P99 and observer-memory gate before declaring Day35 complete.'
elif failures.get('RoomStatus:1004',0):
    investigation = 'Use the now-closed public WAL to map the timed-out statuses to their exact room histories, classify first-roster versus later status, and attribute time to committed cutoff, dispatch, worker or Apply before altering budgets.'
elif failures.get('MatchStatus:1004',0) or failures.get('RoomReady:1004',0):
    investigation = 'Use the now-closed public WAL and gateway records to correlate the new first timed-out cohort requests with the exact Authority submit, durable ACK, and publication interval. Preserve the formal workload, deadline, and memory caps.'
else:
    investigation = 'Read the actual public controller terminal phase and report the first unreached original gate before selecting another source change.'
entry = {
    'state':'locally committed, 17 normal Debug UBSan executions passed, Release rebuilt; original public run closed',
    'commit':head,'parent':parent,'worktree':str(root), 'debug':debug,'release':release,'graph':graph_record,
    'normal_executions':17,'original_requirement':requirement,'caps_changed':False,
    'public':{'run':str(run),'run_evidence':pin(e),'audit':pin(a),'result':result,
              'phases':phases,'failure_counts':failures,'sampled_role_rss_bytes':rss,'connection':connection,
              'scheduler_metrics':metrics,'owned_services_and_postgres_closed':True,'elapsed_seconds':audit['elapsed_seconds']},
    'single_run_comparison':comparison,'remote_push_or_tag':False,
}
progress['day35_first_roster'] = entry
progress['last_goal_turn_classification'] = 'progress'
progress['graph_evidence'] = graph_record
progress['graph_report'] = str(g)
progress['graph_status'] = graph['status']+'; preserved '+graph['baselineCommit']+'; domain graph uninitialized'
progress['native_serial_window'] = {'owner':'Root','session_id':None,'live_private_services':0,
    'state':'First roster public run closed; controller, all six service roles, and private PostgreSQL audited and reaped.'}
progress['next_source_investigation'] = investigation
progress['next'] = 'Continue ordinary Day35 acceptance under the original public and memory profile. '+investigation
progress['updated_unix_ns'] = time.time_ns()
progress['updated_unix'] = progress['updated_unix_ns']/1e9
progress['previous_ledger_sha256'] = expected_ledger
temp = ledger.with_suffix('.update.json')
assert not temp.exists()
with temp.open('x') as f:
    json.dump(progress,f,ensure_ascii=False,indent=2)
    f.write(chr(10))
assert read(temp)['day35_first_roster']['public']['audit']['sha256'] == sha(a)
assert sha(ledger) == expected_ledger
temp.replace(ledger)
print(json.dumps({'ledger_sha256':sha(ledger),'commit':head,'comparison':comparison,
    'connection':connection,'rss_mib':{k:round(v/(1024*1024),2) for k,v in rss.items()},'metrics':metrics,
    'result':result,'graph':graph_record,'next':investigation},ensure_ascii=False,indent=2))

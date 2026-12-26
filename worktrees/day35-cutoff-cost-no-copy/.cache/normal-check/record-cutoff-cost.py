from collections import Counter
from datetime import datetime
from pathlib import Path
import hashlib
import json
import os
import subprocess
import time

main = Path('/home/wzt/ArenaServer')
root = main / '.cache/worktrees/day35-cutoff-cost-no-copy'
out = root / '.cache/normal-check'
ledger = main / '.cache/64day-progress.json'
parent = '47465bd4fb59682affb5e3812da403e3d5316e29'
expected_ledger = '4c24ed6166f5f8937bcf2909d79a823d5fd6ee92fa92c8b60614fd3785815cc1'

def read(path):
    return json.loads(Path(path).read_text())

def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):
            h.update(b)
    return h.hexdigest()

def git(*args):
    return subprocess.check_output(['git',*args],cwd=root,text=True).strip()

def pin(path):
    return {'evidence':str(path),'sha256':sha(path)}

def peak_rss(path):
    result={}
    for sample in read(path)['samples']:
        for role,data in sample['roles'].items():
            result[role]=max(result.get(role,0),data['rss_bytes'])
    return result

def playing(path, indices):
    result, n={}, 0
    with next((path/'logs').glob('lobby-*.log')).open('r') as f:
        for line in f:
            if 'event=room_phase ' not in line or 'phase=Playing ' not in line:
                continue
            n+=1
            if n not in indices:
                continue
            stamp=datetime.fromisoformat(line[1:line.index(']')])
            if n==1:start=stamp
            result[n]=round((stamp-start).total_seconds(),3)
    return result
def failure_counts(audit):
    return {
        {'44':'MatchStatus','54':'RoomReady','56':'RoomStatus'}.get(str(x['msg']),str(x['msg']))+':'+str(x['code']):x['count']
        for x in audit['public_requests'] if x['code']
    }
def metrics(audit):
    t=audit['formation_timing']; result={}
    for name in ('data_bytes','data_bytes_peak','data_byte_rejected','ready_dispatch_advances','first_roster_dispatch_advances','room_queries_on_publication','match_statuses_on_publication'):
        result[name]=t[name]
    b=t['authority_batches']['room_builder']
    result.update(committed_physical_room_ticks=audit['lobby_stop']['room_ticks'],
                  apply_bearing_batches=b['with_applies'],journal_commits=t['journal']['committed'],
                  builder_prepare_p99_bin_upper_ms=audit['bound_histogram_summary']['samples']['batch.room_builder.build']['p99_upper_ms'],
                  builder_prepare_over_10ms_count=audit['bound_histogram_summary']['samples']['batch.room_builder.build']['over_10ms'],
                  builder_count=b['build']['count'])
    return result

assert sha(ledger)==expected_ledger
progress=read(ledger); assert progress['status']=='active'
head=git('rev-parse','HEAD'); assert git('rev-parse','HEAD^')==parent and not git('status','--porcelain')
debug=read(out/'latest-debug.json'); release=read(out/'latest-release.json')
assert all(sha(x['evidence'])==x['sha256'] and read(x['evidence'])['status']=='passed' for x in (debug,release))
assert read(release['evidence'])['source_commit']==head
assert sum(x['count'] for x in read(debug['evidence'])['tests'].values())==20
gp=out/'graph-preflight-cutoff-cost.json'; g=read(gp)
counts=Counter('deleted' if x.get('deleted') else x['evidence']['status'] for x in g['analyses'].values())
assert g['sourceCommit']==head and g['baselinePreserved']
gc={'path':str(gp),'sha256':sha(gp),'target_source_commit':head,'analyzed_source_commit':g['baselineCommit'],**counts,
    'fresh':len(g['freshAnalysisFiles']),'baseline_preserved':True,
    'scope':['RoomMigration immutable Accept validation and exact appended protobuf size','normal stage and differential regression'],
    'baseline_artifact_sha256':g['preservedBefore']['.ua/knowledge-graph.json']}
c=read(out/'public-candidate.json');run=Path(c['run']);fixture=Path(c['root'])
ap=run/'runtime-audit-formation.json'; ep=run/'evidence.json'
a,e=read(ap),read(ep)
assert e['source_commit']==head and a['evidence_sha256']==sha(ep)
assert a['all_known_owned_births_gone'] and a['fixture_closed'] and e['controller_reaped']
pub=a['public_result']; assert not pub['cleanup_errors']
sample=e['external_process_samples']; assert sha(sample['path'])==sample['sha256']
rss=peak_rss(sample['path']); assert len(rss)==7
connection={n:int(v) for n,v in (s.split('=') for s in a['gateway_admission'].split()[1:])}
ph=a['phase_counts']; failures=failure_counts(a)
baseline=progress['day35_b256_experiment']
ba=Path(baseline['audit']['evidence']);assert sha(ba)==baseline['audit']['sha256']
base=read(ba)
base_root=Path(read(ba.parent/'evidence.json')['root'])
indices={1,100,200,400,600,669,800,901,1001,ph.get('Playing',0)}
ms={'B256_before':playing(base_root,indices),'B256_optimized':playing(fixture,indices)}
settings=read(c['spec'])['fixture']['capacity_environment']
assert settings['ARENA_LOBBY_COORDINATOR_BATCH']=='256' and settings['ARENA_LOBBY_COORDINATOR_DATA_BYTES']=='268435456'
stat={k:pub[k] for k in ('failure_kind','original_load_gates','full_day35_acceptance','observer_heap_qualified','phases','setup_playing_workers','normal_p99_upper_nanos','normal_seen') if k in pub}
p_e=pub.get('producer_evidence',{})
if p_e.get('birth'):
    stat['same_boot_process_birth_delta_seconds']=(int(p_e['birth'])-int(e['controller_birth']))/os.sysconf('SC_CLK_TCK')
    assert p_e['reaped'] and p_e['group_gone']
if pub['full_day35_acceptance']:
    next_step='Review original P99, hot, observer and all original capacity gates against raw durable qualification evidence before marking any work complete.'
elif 'single-arm' in pub['phases']:
    next_step='Examine the actual measured warmup/steady/tail gate and preserve the user-confirmed final durable ACK time origin and endpoint.'
elif pub['phases'][-1]=='takeover':
    next_step='Full cohort reaches producer takeover before formal measurement. Quantify remaining setup overrun versus the preserved harness guard; target serialized lease renewal group writes and current runtime throughput, and distinguish the original Notion steady acceptance from this harness guard.'
else:
    next_step='Use closed public logs and remaining timeout WAL chains for the first failed cohort operation. Preserve original load, ACK metric and memory boundaries.'
entry={
 'source_commit':head,'parent':parent,'worktree':str(root),'debug':debug,'normal_executions':20,'release':release,'graph':gc,
 'configured_batch':256,'frozen_observer_gate':2097152,'capacity_change_from_B256':False,
 'evidence':pin(ep),'audit':pin(ap),'closed':True,'elapsed_seconds':a['elapsed_seconds'],'phase_counts':ph,
 'public_outcome':stat,'request_failures':failures,'sampled_peak_rss_bytes':rss,'connection':connection,
 'baseline':baseline['audit'],'playing_wall_seconds_from_first':ms,'stage_metrics_comparison':{'before':metrics(base),'after':metrics(a)},
 'scopes':'Stage percentiles and wall times are descriptive. Original P99 is from nominal scheduled due through final durable WAL ACK at steady load.',
}
cmp=out/'sanitized-cutoff-cost-comparison.json'
cmp.write_text(json.dumps(entry,ensure_ascii=False,indent=2)+chr(10))
entry['sanitized_comparison']=pin(cmp)
progress['day35_cutoff_cost_no_copy']=entry
progress['last_goal_turn_classification']='progress'
progress['graph_report']=str(gp);progress['graph_evidence']=gc
progress['graph_status']=g['status']+'; preserved '+g['baselineCommit']+'; domain graph uninitialized'
progress['native_serial_window']={'owner':'Root','session_id':None,'live_private_services':0,'state':'No-copy cost B256 controller and all owned services/PG audited and reaped.'}
progress['next_source_investigation']=next_step
progress['next']='Continue full Day35 ordinary acceptance. '+next_step
progress['updated_unix_ns']=time.time_ns()
progress['updated_unix']=progress['updated_unix_ns']/1e9
progress['previous_ledger_sha256']=expected_ledger
tmp=ledger.with_suffix('.update.json');assert not tmp.exists()
with tmp.open('x') as f:f.write(json.dumps(progress,ensure_ascii=False,indent=2)+chr(10))
assert sha(ledger)==expected_ledger
tmp.replace(ledger)
print(json.dumps({'ledger':sha(ledger),'comparison':pin(cmp),'commit':head,'phases':ph,'failures':failures,
 'public_outcome':stat,'rss_mib':{k:round(v/1048576,2) for k,v in rss.items()},'metrics':entry['stage_metrics_comparison'],
 'playing':ms,'connections':connection,'graph':gc},indent=2,ensure_ascii=False))

#!/usr/bin/env python3
"""Read only terminal v10 evidence; preserve original metrics and component scope."""
from pathlib import Path
import argparse,csv,hashlib,json

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
a=argparse.ArgumentParser();a.add_argument('run',type=Path);args=a.parse_args();run=args.run.resolve()
base=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-ingress-business-errors-formal-v10')
assert run.is_relative_to(base) and run.name.startswith('supervised-formal-v10-')
p=run/'evidence.json';e=json.loads(p.read_text());assert e['source_commit']=='a939c39705562ba0cd4ab60d83d64b75afd82859'
assert e['all_processes_gone'] and e['all_threads_gone'] and e['group_gone'], 'Native must finish before offline analysis'
result=e.get('result') or {};hot=e.get('hot_final');resource=run/'state/resources.csv';rows=[];resource_sha=None
if resource.exists():
 resource_sha=sha(resource)
 with resource.open() as f:rows=list(csv.DictReader(f))
 assert sha(resource)==resource_sha

def peak(*fields):
 return max((sum(int(row[k]) for k in fields) for row in rows),default=None)
generation=(e.get('component_worker_finals') or [{}])[-1].get('owner_generation')
live=[r for r in rows if generation is not None and int(r['owner_generation'])==generation and int(r['coordinator_counter_available'])==1]
positive=[r for r in live if int(r['coordinator_rejected'])>0]
p99=result.get('p99_upper_ns');p99=float(p99)/1000000 if isinstance(p99,(int,float)) or (isinstance(p99,str) and p99.isdecimal()) else None
native_met=e.get('native_original_gates_met')
status='COMPONENT_NATIVE_GATES_MET_PRODUCTION_SCOPE_PENDING' if native_met else ('DAY35_ORIGINAL_HARD_ACCEPTANCE_NOT_PASSED' if result else 'RUN_INCONCLUSIVE_PRESERVED')
summary={'status':status,'source_commit':e['source_commit'],'implemented':'Closed typed Input/Ready ingress, shared interpreter, immutable Core leaf + independent metadata, post-authorized business errors retain metadata-only WAL; earlier hazards keep full fallback; Service uses actual API; WAL-only receipt selector',
 'ordinary_regression_tests':145,'product_Release_build':'ArenaLobby PASS; no productservice executed',
 'full_profile':{'normal_rooms':1000,'hot_rooms':1,'signed_sessions':2002,'measurement_seconds':60,'expected_normal_tick_samples':1200000,'metric':'original scheduled due -> final canonical durable ACK including WAL','scope':'single component PID, two RoomWorker objects and real internal RPC; public Gateway admission not exercised'},
 'normal':{'selected_samples':result.get('sample_count'),'P99_upper_ms':p99,'expected':result.get('expected'),'missing':result.get('missing'),'late_selected':result.get('late_selected'),'aggregate_auto_applied':result.get('auto_applied'),'aggregate_callbacks_are_not_selected_samples':True,'raw':result},
 'hot':hot,'queue_depth':{'sampled_Data_peak':peak('coordinator_queued_data_actions'),'sampled_Control_peak':peak('coordinator_queued_control_actions'),'sampled_simultaneous_total_peak':peak('coordinator_queued_data_actions','coordinator_queued_control_actions'),'configured_Data_cap':256,'configured_Control_cap':128,'configured_total_cap':384},
 'Co_public_counters':{'generation':generation,'available_sample_count':len(live),'first_positive_sample':{k:positive[0][k] for k in ['phase','mono_ns','coordinator_rejected']} if positive else None,'rejection_cause':'unattributed without private trace; no inferred OVERLOADED label'},
 'resources':{'sampled_RSS_peak_KiB':peak('rss_kb'),'sampled_VmHWM_peak_KiB':peak('hwm_kb'),'sampled_FD_peak':peak('fd'),'sampled_internal_Worker_RPC_peers_peak':peak('worker_a_peers','worker_b_peers'),'public_Gateway_connection_peak':None,'sampled_peaks_are_lower_bounds':True,'resource_csv_sha256':resource_sha,'samples':len(rows)},
 'cleanup':{k:e.get(k) for k in ['forced','signals_sent','all_processes_gone','all_threads_gone','group_gone','native_physical_close_proven','fd_before','fd_after','threads_before','threads_after','native_exit']},
 'evidence_stability':{k:e.get(k) for k in ['stable','hashes_stable_before_after','raw_files_may_still_grow']},
 'native_original_gates_met':native_met,'clock_analysis':'separate read-only sidecar evidence; no causal comparison to older runs claimed',
 'graph':{'status':'failed/pending','last_valid_analyzed_source_commit':'b51956d9053cf06b0daa23b552409441b8603bc8','target_source_commit':e['source_commit'],'scope':'Authority/Service/RoomIngress and affected source since old baseline; strict parser failure preserved valid graph'},
 'full_evidence':str(p),'full_evidence_sha256':sha(p),'goal64_complete':False}
assert sha(p)==summary['full_evidence_sha256'];out=run/'summary.json';assert not out.exists(),'Do not overwrite previous report';out.write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps({'status':status,'summary':str(out),'normal':summary['normal'],'resources':summary['resources'],'cleanup':summary['cleanup']},indent=2))

#!/usr/bin/env python3
"""Failure-only offline evidence audit; never an acceptance auditor.
Requires a separately authorized sealed terminal failure binding. Never launches,
signals or modifies business/system state. Unbound runtime metadata hard-rejects.
"""
from pathlib import Path
import argparse,csv,hashlib,json,statistics,subprocess
ROOT=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
BASE=Path(__file__).resolve().parent
COMMIT = 'ae4e4db41bfee17c86954fcb8f8d75cca3f4d72c'
BINDINGS=BASE/'failure-audit-v2-bindings.json'
DEPLOYMENT=BASE/'explicit-deployment.json'
def sha(p):
    digest=hashlib.sha256()
    with Path(p).open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):digest.update(block)
    return digest.hexdigest()
def parsed(line):
    out={}
    for token in line.split():
        if '=' not in token:continue
        k,x=token.split('=',1)
        try:x=int(x)
        except ValueError:pass
        out[k]=x
    return out
def rows(p):
    with p.open() as f:return list(csv.DictReader(f))
def peak(rs,*keys):return max((sum(int(r[k]) for k in keys) for r in rs),default=None)
def proc(pid):
    try:
        q=Path('/proc',str(pid));f=(q/'stat').read_text().rsplit(')',1)[1].split()
        return {'pid':int(pid),'starttoken':int(f[19]),'pgid':int(f[2])}
    except (OSError,ValueError,IndexError):return None
ap=argparse.ArgumentParser();ap.add_argument('--run',type=Path);ap.add_argument('--clock-run',type=Path);ap.add_argument('--bindings',type=Path,default=BINDINGS);ap.add_argument('--execute-offline-audit',action='store_true');args=ap.parse_args()
if not args.execute_offline_audit:raise SystemExit('PREPARED_NOT_EXECUTED: explicit offline grant and --execute-offline-audit required')
binding=json.loads(args.bindings.read_text());assert binding['source_commit']==COMMIT
assert all(binding.get(k) for k in ['build','build_evidence_sha256','ELF','ELF_sha256','run','clock_run','outer_launch','native_evidence_sha256','clock_evidence_sha256','outer_launch_sha256']), 'Actual terminal paths AND allthree terminal hashes required; no future artifacts inferred'
BUILD=Path(binding['build']).resolve();BUILD_SHA=binding['build_evidence_sha256'];DEFAULT_RUN=Path(binding['run']).resolve();DEFAULT_CLOCK=Path(binding['clock_run']).resolve()
run=args.run.resolve() if args.run else DEFAULT_RUN;clock=args.clock_run.resolve() if args.clock_run else DEFAULT_CLOCK
assert run==DEFAULT_RUN and clock==DEFAULT_CLOCK and run.parent==clock.parent==BUILD.parent==BASE
out=run/'sealed-failure-audit-v24-v2.json';assert not out.exists(),'Never overwrite prior audit'
assert sha(run/'evidence.json')==binding['native_evidence_sha256'] and sha(clock/'evidence.json')==binding['clock_evidence_sha256'] and sha(binding['outer_launch'])==binding['outer_launch_sha256'],'Bound terminal evidence drift'
e=json.loads((run/'evidence.json').read_text());w=json.loads((clock/'evidence.json').read_text())
assert e.get('native_exit') is not None and not e.get('raw_files_may_still_grow') and e.get('all_processes_gone') and e.get('all_threads_gone') and e.get('group_gone'),'Terminal native required before reading raw'
assert w.get('status')!='SUPERVISOR_RUNNING' and w.get('all_owned_gone'),'Terminal observers required'
assert e.get('native_exit')==3 and not e.get('native_original_gates_met') and not e.get('formal_slo'), 'Failure-only auditor requires an actual terminal native gate failure; not a success or pending-run verifier'
inputs=[run/'evidence.json',clock/'evidence.json',run/'native.log',run/'trace.stderr.log',run/'clocks.csv',run/'state/resources.csv',clock/'timex.csv',clock/'supervisor-output.log',clock/'sidecar-output.log']
input_before={str(p):sha(p) for p in inputs};checks={};issues=[]
outer_launch=Path(binding['outer_launch']).resolve();outer=json.loads(outer_launch.read_text());outer_modern=outer.get('status')=='ROOT_WRAPPER_RETURNED';outer_legacy=outer.get('status')=='WRAPPER_TERMINAL_INSPECT_NATIVE_EVIDENCE';outer_rc=outer.get('wrapper_rc') if outer_modern else outer.get('rc');inputs.extend([outer_launch,args.bindings,DEPLOYMENT]);input_before.update({str(q):sha(q) for q in [outer_launch,args.bindings,DEPLOYMENT]})
def check(k,value):
    checks[k]=bool(value)
    if not value:issues.append(k)
source_head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip();clean=not subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=ROOT,text=True).strip()
def approved_outer_argv(argv):
    if not isinstance(argv,list) or not all(isinstance(x,str) for x in argv):return False
    approved=(BASE/'run-with-clock.py').resolve()
    offset=2 if len(argv)>1 and Path(argv[1]).resolve()==approved else (1 if argv and Path(argv[0]).resolve()==approved else None)
    if offset is None:return False
    tail=argv[offset:]
    if len(tail)%2:return False
    pairs=dict(zip(tail[::2],tail[1::2]))
    return len(pairs)==len(tail)//2 and set(pairs)<=set(['--commit','--build-dir','--profile']) and pairs.get('--commit')==COMMIT and bool(pairs.get('--build-dir')) and Path(pairs['--build-dir']).resolve()==BUILD and pairs.get('--profile','formal')=='formal'
check('outer_launch_terminal_schema', (outer_modern or outer_legacy) and type(outer_rc) is int and outer_rc in (0,1))
if outer_modern:
    check('outer_argv_binds_approved_wrapper_commit_build',approved_outer_argv(outer.get('argv')))
    check('outer_observer_hash_matches_actual_wrapper',outer.get('observer_sha256')==w.get('observer_plan_sha')==sha(BASE/'observer-plan.json'))
check('outer_wrapper_exit_matches_supervisor',outer_rc==w.get('supervisor_rc'))
check('source_current_committed_clean',source_head==COMMIT==e['source_commit']==w['source_commit'] and clean)
built=json.loads((BUILD/'evidence.json').read_text());check('actual_successful_build_binding',sha(BUILD/'evidence.json')==BUILD_SHA==e.get('actual_build_evidence_sha') and built['source_commit']==COMMIT and built['status']=='BUILT_NOT_RUN' and built['ELF_sha']==binding['ELF_sha256']==e.get('actual_ELF_sha') and Path(built['ELF']).resolve()==Path(binding['ELF']).resolve() and sha(built['ELF'])==built['ELF_sha'])
pin_sets=[e.get(k) for k in ['actual_hashes_before','tracked_hashes_before','actual_hashes_after','tracked_hashes_after']];pins=pin_sets[1] or {};check('four_pin_snapshots_agree',all(v==pins for v in pin_sets))
mismatches=[]
for path,expected in pins.items():
    try:actual=sha(path)
    except OSError as error:actual=repr(error)
    if actual!=expected:mismatches.append({'path':path,'expected':expected,'actual':actual})
check('all_actual_pins_independently_match',bool(pins) and not mismatches)
raw_check=[]
for name,value in e.get('raw_files',{}).items():
    p=run/name;raw_check.append(p.is_file() and p.stat().st_size==value['bytes'] and sha(p)==value['sha256'])
check('raw_files_hash_and_size',len(raw_check)==3 and all(raw_check))
raw={};errors=[]
with (run/'native.log').open(errors='replace') as f:
    for line in f:
        tag=line.split(' ',1)[0]
        if tag in ['SCOPE','BRIDGE_RESULT','AUTOMATIC_INSTANCE','COHORT_CAPTURE','HOT_FINAL','HOT_CAPTURE','HOT_FINAL_ERROR','OWNERS_BARRIER','PHYSICAL_BARRIER','COMPONENT_OWNER_FINAL','COMPONENT_WORKER_FINAL','CAPACITY_CONFIG']:raw.setdefault(tag,[]).append(parsed(line))
        elif line.startswith('BRIDGE_ERROR') or line.startswith('CLOSE_FAILURE'):errors.append(line.rstrip())
def one(k):return raw[k][0] if len(raw.get(k,[]))==1 else {}
result=one('BRIDGE_RESULT');hot=one('HOT_FINAL');auto=one('AUTOMATIC_INSTANCE');scope=one('SCOPE');capture=one('COHORT_CAPTURE');hotcap=one('HOT_CAPTURE')
check('raw_terminal_records_equal_evidence',result==e.get('result') and hot==e.get('hot_final') and auto==e.get('automatic_instance') and scope==e.get('actual_scope'))
t0,t1=int(auto['T0_ns']),int(auto['T1_ns']);warm=int(auto['warm_start_ns'])
check('original_scope',scope.get('normal_rooms')==1000 and scope.get('hot_rooms')==1 and scope.get('signed_players')==2002 and scope.get('measure_seconds')==60 and scope.get('formal_profile')==1 and scope.get('room_ingress_at_tick')==1 and scope.get('generic_control_flood')==0 and scope.get('public_gateway_auth')==0 and t1-t0==60000000000 and t0-warm==10000000000 and auto.get('worker_uuid_preserved')==1 and e.get('guard_seconds')==300)
owners=raw.get('OWNERS_BARRIER',[]);physical=raw.get('PHYSICAL_BARRIER',[])
check('original_barrier_counts_proven',len(owners)==2 and len(physical)==1 and all(x.get('proven')==1 for x in owners+physical))
check('original_owner_barrier_fields',all(x.get('authority_wal_closed')==x.get('archive_closed')==1 and x.get('controller_pending')==x.get('store_pending')==0 for x in owners))
physical_one=physical[0] if len(physical)==1 else {}
check('original_physical_barrier_fields',all(physical_one.get(k)==1 for k in ['authority_wal_closed','worker_a_wal_closed','worker_b_wal_closed']) and all(physical_one.get(k)==0 for k in ['worker_a_jobs','worker_b_jobs','worker_a_ops','worker_b_ops','worker_a_bytes','worker_b_bytes','worker_a_rpc','worker_b_rpc','worker_a_peers','worker_b_peers']))
check('recorded_owned_closed',e.get('all_processes_gone') and e.get('all_threads_gone') and e.get('group_gone') and not e.get('residual_processes'))
check('wrapper_owned_closed',w.get('all_owned_gone') and not w.get('observer_gaps') and w.get('sidecar_rc')==0)
check('natural_terminal_status_preserved',w.get('sidecar_rc')==0 and ((e.get('native_exit')==3 and w.get('supervisor_rc')==1 and result.get('accepted')==0) or (e.get('native_exit')==0 and w.get('supervisor_rc')==0 and result.get('accepted')==1)))
check('no_force_no_signals_physical_close',not e.get('forced') and not e.get('signals_sent') and not e.get('ungraceful_close') and e.get('native_physical_close_proven') and result.get('physical_closed')==1)
check('FD_threads_closed',e.get('fd_before')==e.get('fd_after') and e.get('threads_before')==e.get('threads_after') and result.get('fd_before')==result.get('fd_after') and result.get('threads_before')==result.get('threads_after'))
outer_identities=[outer.get('identity'),outer.get('child_identity')] if outer_legacy else [];outer_identities=[x for x in outer_identities if x]
identities=list(w.get('owned',[]))+[e.get('native_identity')]+e.get('observed_processes',[])+e.get('observed_threads',[])+outer_identities;identities=[x for x in identities if x]
outer_birth_observations=[]
for old_identity in outer_identities:
    now=proc(old_identity['pid']);outer_birth_observations.append({'recorded':old_identity,'current_PID_identity':now,'recorded_birth_gone':now is None or now['starttoken']!=old_identity['starttoken']})
outer_root_pid=outer.get('root_pid');outer_root_current=proc(outer_root_pid) if type(outer_root_pid) is int and outer_root_pid>0 else None
outer_root_absent=type(outer_root_pid) is int and outer_root_pid>0 and outer_root_current is None
outer_root_observation={'recorded_PID':outer_root_pid,'current_PID_identity':outer_root_current,'PID_absent':outer_root_absent,'birth_token_available':False} if outer_modern else None
if outer_modern:check('outer_Root_PID_absent',outer_root_absent)
check('outer_wrapper_closed',(outer_root_absent and w.get('all_owned_gone') is True) if outer_modern else bool(outer_birth_observations) and all(x['recorded_birth_gone'] for x in outer_birth_observations) and outer.get('child_birth_gone') is True)
outer_resources_available=isinstance(outer.get('resource_before'),dict) and bool(outer.get('resource_before')) and isinstance(outer.get('resource_after'),dict) and bool(outer.get('resource_after')) and 'resources_balanced' in outer
check('outer_resource_balance_no_signals',outer_resources_available and outer.get('resources_balanced') is True and outer.get('resource_before')==outer.get('resource_after') and 'signals' in outer and not outer.get('signals'))
live=[];groups={int(x['pgid']) for x in identities if x.get('pgid')}
for x in identities:
    now=proc(x['pid'])
    if now and now['starttoken']==x['starttoken']:live.append({'owned_identity_still_present':x})
for q in Path('/proc').iterdir():
    if q.name.isdecimal():
        now=proc(int(q.name))
        if now and now['pgid'] in groups:live.append({'owned_group_member':now})
check('independent_proc_all_owned_PID_TID_PGID_gone',bool(identities) and not live)
conservation={'offered_plus_missed_equals_target':hot.get('offered',-1)+hot.get('generator_missed',-1)==6000000,'offered_equals_api_accepted_plus_rejected':hot.get('offered')==hot.get('api_accepted',-1)+hot.get('api_rejected',-1),'accepted_equals_ingress_rejected_plus_completion_rejected_plus_wal':hot.get('api_accepted')==hot.get('ingress_rejected',-1)+hot.get('completion_rejected',-1)+hot.get('wal_admitted',-1),'wal_equals_exclusive_terminal_classes_plus_unresolved':hot.get('wal_admitted')==sum(hot.get(k,-1) for k in ['applied','gap','duplicate','stale','conflict','not_member','invalid','domain_reject','worker_overload','malformed_receipt','unknown_receipts','unresolved']),'confirmed_equals_offered':hot.get('confirmed_in_window')==hot.get('offered'),'no_retry':hot.get('retried')==0,'callbacks_drained':hot.get('callbacks_pending')==0}
wal_classification_fields=['applied','gap','duplicate','stale','conflict','not_member','invalid','domain_reject','worker_overload','malformed_receipt','unknown_receipts','unresolved']
wal_classification={k:hot.get(k) for k in wal_classification_fields}
wal_classification_source={'helper_sha256':'00f284bbd42b5db1f57bd9a097b9f3f7cac5144dfe89a6273de5c2701ae54f5e','anchors':'managed-hot-entry.cpp824-919,1074-1101','meaning':'ActualWAL-ACK selector entersAwaitReceipt. Afterreceipt.applied, parsedroom_input_response choosesone resultbucket; errorEnvelope ERR_UNAVAILABLE isworker_overload, othererrorEnvelope isdomain_reject. All terminalslotsremovedfromawaiting; unresolved isremainingawaiting. unknown isdiagnostic andNOTanother additiveclass.','domain_reject_is_success':False,'cause_or_exact_error_code':'NOT_AVAILABLE fromthisbucket; no inferredauthorization/timeout/storagecause'}
check('wal_classes_are_nonnegative',all(isinstance(hot.get(k),int) and hot[k]>=0 for k in wal_classification_fields))
check('all_conservation_arithmetic',all(conservation.values()))
p99=result.get('p99_upper_ns');p99_ns=int(p99) if isinstance(p99,int) or isinstance(p99,str) and p99.isdecimal() else None
normal={'selected_samples':result.get('sample_count'),'P99_upper_ms':None if p99_ns is None else p99_ns/1000000,'expected':result.get('expected'),'missing':result.get('missing'),'late_selected':result.get('late_selected'),'aggregate_auto_applied':result.get('auto_applied'),'aggregate_callbacks_are_not_selected_samples':True,'raw':result}
check('sample_qualification_and_unavailable_p99_preserved',result.get('sample_count')!=0 or p99_ns is None)
gates={'native_exit0':e.get('native_exit')==0,'normal_accepted':result.get('accepted')==1,'normal_expected1_2M':result.get('expected')==1200000,'normal_seen1_2M':result.get('seen')==1200000,'normal_selected1_2M':result.get('sample_count')==1200000,'normal_missing0':result.get('missing')==0,'normal_errors0':all(result.get(k)==0 for k in ['collector_errors','observer_failures','authority_failed']),'aggregate_callbacks_equal_auto_applied':result.get('callback_total')==result.get('auto_applied'),'original_cohort_capture_available':bool(capture),'original_hot_capture_available':bool(hotcap),'cohort_end_reached':capture.get('end_reached')==1,'hot_actual6M':hot.get('offered')==6000000,'hot_confirmed6M':hot.get('confirmed_in_window')==6000000,'hot_generator_missed0':hot.get('generator_missed')==0,'hot_gap0':hot.get('gap')==0,'hot_unresolved0':hot.get('unresolved')==0,'hot_unknown_boundary_outside0':all(hot.get(k)==0 for k in ['unknown','boundary_unknown','outside_window']),'hot_classification_errors0':all(hot.get(k)==0 for k in ['audit_overflow','unknown_receipts','duplicate','stale','conflict','not_member','invalid','domain_reject','worker_overload','malformed_receipt']),'hot_wal_and_applied_positive':hot.get('wal_admitted',0)>0 and hot.get('applied',0)>0,'no_retry':hot.get('retried')==0,'callbacks_drained':hot.get('callbacks_pending')==0,'p99_finalcanonicalACK_le10ms':p99_ns is not None and p99_ns<=10000000,'physical_noForce':checks['no_force_no_signals_physical_close']}
strict=all(gates.values());check('strict_gate_consistent_with_native',strict==bool(e.get('native_original_gates_met')))
rs=rows(run/'state/resources.csv');generation=(raw.get('COMPONENT_WORKER_FINAL') or [{}])[-1].get('owner_generation');available=[x for x in rs if int(x['owner_generation'])==generation and int(x['coordinator_counter_available'])==1];measure=[x for x in available if t0<=int(x['mono_ns'])<t1];closing=[x for x in available if x['phase'] in ['owners_closed','physical_closed']]
resources={'sampled_RSS_peak_KiB':peak(rs,'rss_kb'),'sampled_VmHWM_peak_KiB':peak(rs,'hwm_kb'),'sampled_FD_peak':peak(rs,'fd'),'sampled_internal_Worker_RPC_peers_peak':peak(rs,'worker_a_peers','worker_b_peers'),'public_Gateway_connection_peak':None,'sampled_peaks_are_lower_bounds':True,'samples':len(rs)}
resources['native_footer_peak_RSS_KiB']=result.get('peak_rss_kb');resources['native_footer_peak_FD']=result.get('peak_fd')
resources['footer_equals_CSV_required']=False;resources['scope_note']='FullresourcesCSV sampledmaxima and nativefooterpeak have distinct observationphases; reportboth. Neither isexactcontinuousRSS/FDpeak or publicconnectionpeak. HWM isprocesshighwater sampledbythisobserver, notaninferredleakproof.'
check('sampled_and_footer_resource_observations_valid',bool(rs) and all(int(x[k])>=0 for x in rs for k in ['rss_kb','hwm_kb','fd']) and isinstance(result.get('peak_rss_kb'),int) and result['peak_rss_kb']>=0 and isinstance(result.get('peak_fd'),int) and result['peak_fd']>=0)
resources['measurement_generation_sampled_RSS_peak_KiB']=peak(measure,'rss_kb');resources['measurement_generation_sampled_FD_peak']=peak(measure,'fd')
queue={'sampled_Data_peak':peak(rs,'coordinator_queued_data_actions'),'sampled_Control_peak':peak(rs,'coordinator_queued_control_actions'),'sampled_simultaneous_total_peak':peak(rs,'coordinator_queued_data_actions','coordinator_queued_control_actions'),'configured_Data_cap':scope.get('coordinator_data_action_cap'),'configured_Control_cap':scope.get('coordinator_control_action_cap'),'configured_total_cap':scope.get('coordinator_total_action_cap')}
deployment=json.loads(DEPLOYMENT.read_text());profiles=deployment['profiles'];env=deployment['production_lobby_environment'];commands=int(env['ARENA_LOBBY_ROOM_COMMANDS']);data_limit=int(env['ARENA_LOBBY_COORDINATOR_DATA_BYTES']);inflight=sum(int(x['maxInflight']) for x in profiles);batch=min(inflight,max(1,commands//2),4096)
capacity={'profiles':profiles,'inflight':inflight,'Data':2*inflight,'Control':inflight,'Admin':inflight,'RPC':inflight,'batch':batch,'data_application_credit_bytes':data_limit,'authority_commands':commands,'actual_capacity_records':raw.get('CAPACITY_CONFIG',[]),'Health_capacity_advertisement':False,'RSS_bound_claim':False}
check('explicit_authorized_deployment_model',len(profiles)==2 and {x['nodeId'] for x in profiles}=={'room-a','room-b'} and all(x['maxInflight']==64 for x in profiles) and inflight==128 and batch==128 and commands==1024 and data_limit==1073741824 and json.loads(env['ARENA_ROOM_WORKER_PROFILES'])==profiles and deployment['worker_profiles_apply_exactly_to_actual_configs'])
expected_capacity={'worker_profile_count':len(profiles),'authority_commands':commands,'coordinator_inflight_model':inflight,'coordinator_data_model':2*inflight,'coordinator_control_model':inflight,'coordinator_admin_model':inflight,'coordinator_rpc_model':inflight,'coordinator_batch_model':batch,'coordinator_data_bytes':data_limit,'data_credit_is_rss':0,'profiles_are_health_advertisements':0}
check('actual_capacity_records_match_explicit_model',len(capacity['actual_capacity_records'])==2 and all(all(x.get(k)==v for k,v in expected_capacity.items()) for x in capacity['actual_capacity_records']) and scope.get('coordinator_max_batch')==batch and scope.get('coordinator_max_inflight')==inflight)
check('sampled_queue_bounds',queue['sampled_Data_peak']<=queue['configured_Data_cap']==2*inflight and queue['sampled_Control_peak']<=queue['configured_Control_cap']==inflight and queue['sampled_simultaneous_total_peak']<=queue['configured_total_cap']==3*inflight)
co={'generation':generation,'measurement_sample_count':len(measure),'measurement_sampled_cumulative_peak':peak(measure,'coordinator_rejected'),'close_samples':[{k:x[k] for k in ['phase','mono_ns','coordinator_rejected']} for x in closing],'owner_final_raw':raw.get('COMPONENT_OWNER_FINAL'),'worker_final_raw':raw.get('COMPONENT_WORKER_FINAL'),'cause':'UNAVAILABLE without private Co attribution; no OVERLOADED/shutdown cause inferred','meaning':'Public cumulative sampled peaks are lower bounds; original T0<=mono<T1 excludes warm/tail. Close counters are not phase rejection counts.'}
qos_fields=['authority_ingress_qos_rejected','authority_ingress_qos_activated']
qos_available=[x for x in rs if int(x['owner_generation'])==generation and int(x['authority_journal_counter_available'])==1]
qos_measure=[x for x in qos_available if t0<=int(x['mono_ns'])<t1]
qos_generations=sorted({int(x['owner_generation']) for x in rs})
qos={'active_owner_generation':generation,'resource_availability_field':'authority_journal_counter_available','sampled_cumulative_fields':qos_fields,'by_generation':[],'active_measurement_sample_count':len(qos_measure),'active_measurement_sampled_cumulative_peaks':{k:peak(qos_measure,k) for k in qos_fields},'active_measurement_first_last':[{k:x[k] for k in ['phase','mono_ns','owner_generation','authority_journal_counter_available']+qos_fields} for x in ([qos_measure[0],qos_measure[-1]] if qos_measure else [])],'active_close_samples':[{k:x[k] for k in ['phase','mono_ns','owner_generation','authority_journal_counter_available']+qos_fields} for x in qos_available if x['phase'] in ['owners_closed','physical_closed']],'owner_final_raw':raw.get('COMPONENT_OWNER_FINAL'),'worker_final_raw':raw.get('COMPONENT_WORKER_FINAL'),'meaning':'Cumulative admission diagnostics qualified by availability and owner generation. Sampled peaks are lower bounds; unavailable numeric zeros are UNAVAILABLE. These are not HOT business classifications, unique-member counts, final ACK samples, exact phase rejection counts or causal attribution. Observation overhead unmeasured.'}
for g in qos_generations:
    rr=[x for x in rs if int(x['owner_generation'])==g];aa=[x for x in rr if int(x['authority_journal_counter_available'])==1]
    qos['by_generation'].append({'owner_generation':g,'all_samples':len(rr),'available_samples':len(aa),'unavailable_samples':len(rr)-len(aa),'available_cumulative_sampled_peaks':{k:peak(aa,k) for k in qos_fields}})
check('qos_qualifies_availability_and_active_generation',bool(qos_measure) and all(int(x['authority_journal_counter_available'])==1 and int(x['owner_generation'])==generation for x in qos_measure))
check('qos_cumulative_monotonic_per_available_generation',all(all(int(b[k])>=int(a[k]) for a,b in zip(aa,aa[1:])) for g in qos_generations for aa in [[x for x in rs if int(x['owner_generation'])==g and int(x['authority_journal_counter_available'])==1]] for k in qos_fields))
credit_fields=['coordinator_data_credit_bytes','coordinator_data_credit_peak','coordinator_data_byte_rejected']
credit_available=[x for x in rs if int(x['coordinator_counter_available'])==1];credit_measure=[x for x in credit_available if int(x['owner_generation'])==generation and t0<=int(x['mono_ns'])<t1]
credit={'active_owner_generation':generation,'resource_availability_field':'coordinator_counter_available','configured_application_credit_bytes':data_limit,'active_measurement_sample_count':len(credit_measure),'active_measurement_sampled_peaks':{k:peak(credit_measure,k) for k in credit_fields},'by_generation':[],'active_measurement_first_last':[{k:x[k] for k in ['phase','mono_ns','owner_generation']+credit_fields} for x in ([credit_measure[0],credit_measure[-1]] if credit_measure else [])],'active_close_samples':[{k:x[k] for k in ['phase','mono_ns','owner_generation']+credit_fields} for x in credit_available if int(x['owner_generation'])==generation and x['phase'] in ['owners_closed','physical_closed']],'meaning':'Used is instantaneous application capture-credit occupancy; peak and rejected are cumulative diagnostics, qualified by availability and owner generation. Unavailable zeros are not observations. Sampled maxima are lower bounds; rejection deltas are not exact phase causes or HOT business classifications. Credit excludes separate bounded native buffers/Control/Authority/Worker owners and is not whole RSS. No new SLO gate requires rejection zero.'}
for g in sorted({int(x['owner_generation']) for x in rs}):
    rr=[x for x in rs if int(x['owner_generation'])==g];aa=[x for x in rr if int(x['coordinator_counter_available'])==1]
    credit['by_generation'].append({'owner_generation':g,'all_samples':len(rr),'available_samples':len(aa),'unavailable_samples':len(rr)-len(aa),'available_sampled_peaks':{k:peak(aa,k) for k in credit_fields}})
check('sampled_data_credit_within_actual_application_budget',bool(credit_available) and all(0<=int(x['coordinator_data_credit_bytes'])<=int(x['coordinator_data_credit_peak'])<=data_limit and int(x['coordinator_data_byte_rejected'])>=0 for x in credit_available))
check('credit_peak_rejected_monotonic_per_available_generation',all(all(int(b[k])>=int(a[k]) for a,b in zip(aa,aa[1:])) for g in {int(x['owner_generation']) for x in rs} for aa in [[x for x in credit_available if int(x['owner_generation'])==g]] for k in credit_fields[1:]))
cr=rows(run/'clocks.csv');points=[{'mono':(int(x['mono_before_ns'])+int(x['mono_after_ns']))//2,'rt':int(x['realtime_ns']),'raw':int(x['raw_ns']),'before':int(x['mono_before_ns']),'after':int(x['mono_after_ns'])} for x in cr]
def phases(a,b):return [name for name,lo,hi in [('bootstrap',-10**30,warm),('warm',warm,t0),('measure',t0,t1),('tail',t1,10**30)] if a<hi and b>=lo]
steps=[];backs=[];ratios=[];mono_gaps=[];rt_gaps=[]
for left,right in zip(points,points[1:]):
    dm=right['mono']-left['mono'];dr=right['raw']-left['raw'];dt=right['rt']-left['rt'];mono_gaps.append(dm);rt_gaps.append(dt)
    if dm>0:ratios.append(dr/dm)
    item={'mono_begin_ns':left['mono'],'mono_end_ns':right['mono'],'relative_T0_seconds':[(left['mono']-t0)/1e9,(right['mono']-t0)/1e9],'delta_MONO_ns':dm,'delta_RAW_ns':dr,'delta_REALTIME_ns':dt,'REALTIME_minus_MONO_delta_ns':dt-dm,'overlap':phases(left['mono'],right['mono'])}
    if dt<0:backs.append(item)
    if abs(dt-dm)>=100000000:steps.append(item)
check('all_clock_brackets_and_MONO_RAW_increase',len(points)>1 and all(x['before']<=x['after'] for x in points) and all(b['mono']>a['mono'] and b['raw']>a['raw'] for a,b in zip(points,points[1:])))
def span(ps):
    if len(ps)<2:return None
    a,b=ps[0],ps[-1];dm=b['mono']-a['mono'];return {'MONO_seconds':dm/1e9,'RAW_seconds':(b['raw']-a['raw'])/1e9,'REALTIME_seconds':(b['rt']-a['rt'])/1e9,'RAW_over_MONO':(b['raw']-a['raw'])/dm if dm else None}
tx=rows(clock/'timex.csv');snap=[x for x in tx if x['event']=='snapshot'];term=[x for x in tx if x['event']=='terminal'];native=e['native_identity'];changes=[];previous=None
for x in snap:
    parameters=tuple(int(x[k]) for k in ['tick_us','freq_scaled_ppm','status','offset'])
    if previous is not None and parameters!=previous:
        changes.append({'mono_bracket_ns':[int(x['mono_before_ns']),int(x['mono_after_ns'])],'relative_T0_seconds':[(int(x['mono_before_ns'])-t0)/1e9,(int(x['mono_after_ns'])-t0)/1e9],'tick_us':parameters[0],'freq_scaled_ppm':parameters[1],'freq_ppm':float(x['freq_ppm']),'status':parameters[2],'offset':parameters[3]})
    previous=parameters
check('mode0_sidecar_identity_terminal',bool(snap) and all(int(x['pid'])==int(x['tgid'])==native['pid'] and int(x['starttoken'])==native['starttoken'] and int(x['errno'])==0 and int(x['requested_modes'])==0 and int(x['mono_after_ns'])>=int(x['mono_before_ns']) for x in snap) and len(term)==1 and term[0]['reason']=='identity_gone' and w.get('sidecar_rc')==0)
clock_analysis={'original_phase_boundaries_ns':{'warm_start':warm,'T0':t0,'T1':t1},'first_sample':points[0] if points else None,'last_sample':points[-1] if points else None,'clock_sample_count':len(points),'all_adjacent_pairs_scanned':max(0,len(points)-1),'full_span':span(points),'within_original_window_sample_count':sum(t0<=x['mono']<t1 for x in points),'within_original_window_span':span([x for x in points if t0<=x['mono']<t1]),'realtime_backward_step_count':len(backs),'realtime_backward_steps':backs,'large_REALTIME_vs_MONO_discontinuity_threshold_ns':100000000,'large_REALTIME_vs_MONO_discontinuities':steps,'max_MONO_sample_gap_ns':max(mono_gaps,default=None),'min_REALTIME_adjacent_gap_ns':min(rt_gaps,default=None),'max_REALTIME_adjacent_gap_ns':max(rt_gaps,default=None),'local_RAW_over_MONO_min_max_median':[min(ratios),max(ratios),statistics.median(ratios)] if ratios else None,'timex_snapshot_count':len(snap),'tick_us_values':sorted({int(x['tick_us']) for x in snap}),'freq_ppm_range':[min(float(x['freq_ppm']) for x in snap),max(float(x['freq_ppm']) for x in snap)] if snap else None,'rate_parameter_changes':changes,'sidecar_terminal':term,'interpretation':'Actual measured clock evolution only. 100ms discontinuity candidates do not exclude smaller forward adjustments. Bracket endpoints bound association; no system settings changed and no causal performance comparison claimed.'}
armed_rows=[x for x in rs if x['phase']=='armed'];measurement_started=bool(armed_rows) and hot.get('offered',0)>0
failure_stage={'armed_sample_count':len(armed_rows),'armed_samples':armed_rows,'measurement_started':measurement_started,'capture_available':bool(capture),'hot_capture_available':bool(hotcap),'original_warm_seconds':(t0-warm)/1e9,'original_measure_seconds':(t1-t0)/1e9,'original_tail_guard_seconds':30,'error_lines':errors,'capture_absence_interpretation':'Finalcapturepathnotreached; actualBRIDGE_ERRORsourcebranch governs. Nullcapturedoesnotmeanmeasurementneverstarted and cannotbeexplainedonlybyHOTgatefalse.','selected_due_plus_missing':result.get('seen',-1)+result.get('missing',-1),'automatic_tick_debt_scope':'auto_* aggregates automaticRoomtickdebt across1001 NORMAL+HOTrooms; distinctfromHOTinputmessage backlog, notNORMAL-only.','due_ledger':{k:result.get(k) for k in ['callback_total','auto_applied','auto_due','auto_admitted','pending_auto_debt']}}
failure_stage['measurement_named_fields_qualification']='Observed after recorded arm and actual HOT offers; original cohort completion remains a separate qualification.' if measurement_started else 'MEASUREMENT_NOT_ESTABLISHED: measurement_generation and measurement_* fields select planned T0/T1 timestamps and owner generation only; cleanup or closing samples after planned T0 do not prove an armed or completed 60-second measurement; inspect recorded arm and actual HOT offers separately.'
failure_stage['automatic_tick_debt_phase_scope']='Whole-instance automatic tick diagnostics across all 1001 NORMAL+HOT rooms, not phase-restricted and may include warm/tail activity; not selected normal cohort samples and not HOT input-message backlog.'
resources['planned_window_observation_qualification']={'measurement_started':measurement_started,'interpretation':failure_stage['measurement_named_fields_qualification']}
check('normal_due_ledger_preserved',result.get('callback_total')==result.get('auto_applied') and result.get('auto_due',-1)-result.get('auto_applied',-1)==result.get('pending_auto_debt') and result.get('auto_admitted',-1)>=result.get('auto_applied',0))
check('selected_seen_missing_and_samples_qualification',result.get('seen',-1)+result.get('missing',-1)==result.get('expected')==1200000 and result.get('sample_count')==result.get('seen') and result.get('late_selected',-1)<=result.get('seen',-2))
check('sealed_hard_acceptance_failure_explicit',not strict and not bool(e.get('formal_slo')) and result.get('accepted')==0 and e.get('native_exit')==3)
input_after={str(p):sha(p) for p in inputs};check('original_inputs_unchanged',input_before==input_after)
closure={'native_exit':e.get('native_exit'),'supervisor_exit':w.get('supervisor_rc'),'sidecar_exit':w.get('sidecar_rc'),'all_recorded_birth_identities':identities,'live_owned_ID_or_PGID':live,'observer_gaps':w.get('observer_gaps'),'supervisor_FD_before_after':[e.get('fd_before'),e.get('fd_after')],'supervisor_threads_before_after':[e.get('threads_before'),e.get('threads_after')],'native_FD_before_after':[result.get('fd_before'),result.get('fd_after')],'native_threads_before_after':[result.get('threads_before'),result.get('threads_after')],'forced':e.get('forced'),'signals_sent':e.get('signals_sent'),'scope_limit':e.get('identity_scope_limit'),'launch_metadata_source':'Original bound V24 launch metadata; no synthetic identities or timestamps.','outer_runner_and_wrapper_gone':checks['outer_wrapper_closed'],'outer_wrapper_resources_before_after':[outer.get('resource_before'),outer.get('resource_after')],'outer_resources_available':outer_resources_available,'outer_launch_schema':outer.get('status'),'outer_Root_PID_observation':outer_root_observation,'outer_identity_scope':'ROOT_WRAPPER_RETURNED has PID-only Root closure plus recorded wrapper-owned child births; outer Root/wrapper birth tokens and parent resources are unavailable' if outer_modern else 'Original legacy recorded birth identities','outer_raw_identities':outer_identities,'outer_birth_observations':outer_birth_observations,'outer_recorded_child_birth_gone':outer.get('child_birth_gone')}
status='SEALED_V24_FAILURE_AUDIT_COMPLETE_HARD_GATE_FAIL_PRESERVED' if all(checks.values()) else 'SEALED_V24_FAILURE_AUDIT_GAPS_PRESERVED'
audit={'status':status,'formal_slo':False,'source_commit':COMMIT,'tracked_worktree_clean':clean,'run':str(run),'checks':checks,'issues':issues,'input_sha256':input_before,'audit_script_sha256':sha(__file__),'pins':{'actual_count':len(pins),'independently_rehashed_count':len(pins),'mismatches':mismatches,'four_recorded_snapshots_equal':checks['four_pin_snapshots_agree']},'normal':normal,'original_gate_observations':gates,'native_original_gates_met':e.get('native_original_gates_met'),'independently_reconstructed_strict_gates_met':strict,'hot_conservation':{**conservation,'raw':hot,'raw_errors':raw.get('HOT_FINAL_ERROR'),'exclusive_WAL_terminal_classes':wal_classification,'source_interpretation':wal_classification_source},'co_measure_vs_close':co,'qos_observations':qos,'resources':resources,'queue_depth':queue,'explicit_capacity':capacity,'data_credit_observations':credit,'bindings_sha256':sha(args.bindings),'barriers':{'OWNERS_BARRIER':owners,'PHYSICAL_BARRIER':physical},'closure':closure,'clock_analysis':clock_analysis,'native_error_lines':errors,'failure_stage':failure_stage,'acceptance':'Original strict gate remains authoritative; incomplete selected cohort means P99 unavailable. Aggregate normal callbacks are not selected samples. This is one component PID/twoWorkerobjects/internalRPC, not publicGateway/multiprocess acceptance.'}
out.write_text(json.dumps(audit,indent=2)+'\n')
summary={'status':'DAY35_ORIGINAL_HARD_ACCEPTANCE_NOT_PASSED' if not strict else 'COMPONENT_NATIVE_GATES_MET_PRODUCTION_SCOPE_PENDING','source_commit':COMMIT,'normal':normal,'hot':hot,'resources':resources,'queue_depth':queue,'explicit_capacity':capacity,'data_credit_observations':credit,'Co_public_counters':co,'QoS_public_counters':qos,'cleanup':closure,'native_original_gates_met':e.get('native_original_gates_met'),'independent_audit_checks_pass':all(checks.values()),'audit':str(out),'audit_sha256':sha(out),'clock_caveat':clock_analysis['interpretation'],'clock_actual_observations':{k:clock_analysis[k] for k in ['original_phase_boundaries_ns','first_sample','last_sample','clock_sample_count','all_adjacent_pairs_scanned','full_span','within_original_window_span','realtime_backward_step_count','realtime_backward_steps','max_MONO_sample_gap_ns','local_RAW_over_MONO_min_max_median','tick_us_values','freq_ppm_range']},'clock_actual_rate_parameter_changes':len(changes),'scope':'Single component PID/twoRoomWorkerobjects/internalRPC; publicGateway connection peak unavailable. All sampled resource maxima are lower bounds. No causal comparison to prior instrumented/uninstrumented runs.'}
summary_path=run/'sealed-failure-summary-v24-v2.json'
if summary_path.exists():summary_path=run/'sealed-failure-summary-v24-v2.offline-audit.json'
assert not summary_path.exists(),'Never overwrite prior summary'
summary_path.write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps({'status':status,'audit':str(out),'audit_sha256':sha(out),'summary':str(summary_path),'summary_sha256':sha(summary_path),'checks_pass':all(checks.values()),'issues':issues,'normal':normal,'resources':resources,'hot':hot,'clock_backward_steps':len(backs),'clock_large_discontinuities':len(steps),'all_owned_gone':not live},indent=2))
raise SystemExit(0 if all(checks.values()) else 1)

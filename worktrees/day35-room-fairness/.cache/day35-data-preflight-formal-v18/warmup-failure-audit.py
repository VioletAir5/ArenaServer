#!/usr/bin/env python3
"""Audit one terminal automatic warmup failure; never runs business code or modifies raw evidence."""
from pathlib import Path
import argparse,csv,hashlib,json,statistics,subprocess
ROOT=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');BASE=Path(__file__).resolve().parent
COMMIT='c24c36ebc8406a72c7251372e013e0b377eccf49'
RUN=BASE/'supervised-formal-v18-20261107-113845';CLOCK=BASE/'clock-launch-v18-20261107-113845';OUTER=BASE/'formal-launch-20261107-113845-142098/launch.json';BUILD=BASE/'build-20261107-113510-141734/evidence.json'
EXPECTED={Path(k):v for k,v in {'/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-data-preflight-formal-v18/supervised-formal-v18-20261107-113845/evidence.json': '03f039f32b59b3f3fbdad4323bd290b0e0c9afa64160ea9f11ef229a52c42f5b', '/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-data-preflight-formal-v18/clock-launch-v18-20261107-113845/evidence.json': 'e914fe88dcaf4457da62418673b6789e6140ba4f4d7750f46bba267841570e63', '/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-data-preflight-formal-v18/formal-launch-20261107-113845-142098/launch.json': '2c16222d4c87eda3510b07e856abc96421dc0b2ad70027e7bd740f49d94b66c0', '/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-data-preflight-formal-v18/build-20261107-113510-141734/evidence.json': '4fa605155c42723ceb13b73e839d0325d6e546afefdf71264433755986fd5f2d', '/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-data-preflight-formal-v18/offline-audit-v18.py': '27bc7a5700e9482533aa03718f27c10f44693eb52552a297bee8a1cc4f95577a'}.items()}
def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):h.update(block)
    return h.hexdigest()
def proc(pid):
    try:
        f=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split();return {'pid':int(pid),'starttoken':int(f[19]),'pgid':int(f[2])}
    except (OSError,ValueError,IndexError):return None
def parsed(line):
    d={}
    for t in line.split():
        if '=' in t:
            k,v=t.split('=',1)
            try:v=int(v)
            except ValueError:pass
            d[k]=v
    return d
def csvrows(p):
    with p.open() as f:return list(csv.DictReader(f))
def peak(rs,*ks):return max((sum(int(x[k]) for k in ks) for x in rs),default=None)
ap=argparse.ArgumentParser();ap.add_argument('--execute-offline-audit',action='store_true');args=ap.parse_args()
if not args.execute_offline_audit:raise SystemExit('PREPARED_ONLY: explicit offline grant required')
assert all(sha(p)==v for p,v in EXPECTED.items()),'Bound terminal inputs changed'
e=json.loads((RUN/'evidence.json').read_text());w=json.loads((CLOCK/'evidence.json').read_text());outer=json.loads(OUTER.read_text());build=json.loads(BUILD.read_text())
assert e['native_exit']==3 and not e['raw_files_may_still_grow'] and e['all_processes_gone'] and e['all_threads_gone'] and e['group_gone'] and w['all_owned_gone'] and outer['status']=='TERMINAL_REQUIRES_ROOT_AUDIT' and outer['state']=='TERMINAL','No reading growing run'
out=RUN/'warmup-failure-audit.json';assert not out.exists(),'Never overwrite prior audit'
inputs=list(EXPECTED)+[RUN/x for x in e['raw_files']]+[RUN/'state/resources.csv',CLOCK/'timex.csv',CLOCK/'supervisor-output.log',CLOCK/'sidecar-output.log',Path(outer['log'])];before={str(p):sha(p) for p in inputs};checks={}
def check(k,v):checks[k]=bool(v)
head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip();clean=not subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=ROOT,text=True).strip();check('source_current_clean',head==COMMIT==e['source_commit']==w['source_commit']==build['source_commit'] and clean)
check('actual_build_ELF',build['status']=='BUILT_NOT_RUN' and e['actual_build_evidence_sha']==EXPECTED[BUILD] and build['ELF_sha']==e['actual_ELF_sha']=='469e3777037106c9ed7bee888811a89bcf9d761eda0591cd14f3a1f9d1553b54' and sha(build['ELF'])==build['ELF_sha'])
sets=[e[k] for k in ['actual_hashes_before','tracked_hashes_before','actual_hashes_after','tracked_hashes_after']];pins=sets[0];mismatches=[]
for path,expected in pins.items():
    try:actual=sha(path)
    except OSError as error:actual=repr(error)
    if actual!=expected:mismatches.append({'path':path,'expected':expected,'actual':actual})
check('all_actual_pins_and_four_snapshots_stable',bool(pins) and all(x==pins for x in sets) and not mismatches and e['stable'] and e['hashes_stable_before_after'])
check('raw_files_size_hash',len(e['raw_files'])==3 and all((RUN/n).stat().st_size==v['bytes'] and sha(RUN/n)==v['sha256'] for n,v in e['raw_files'].items()))
raw={};errors=[]
with (RUN/'native.log').open(errors='replace') as f:
    for line in f:
        tag=line.split(' ',1)[0]
        if tag in ['BRIDGE_RESULT','SCOPE','AUTOMATIC_INSTANCE','COHORT_CAPTURE','HOT_CAPTURE','HOT_FINAL','CAPACITY_CONFIG','OWNERS_BARRIER','PHYSICAL_BARRIER','COMPONENT_OWNER_FINAL','COMPONENT_WORKER_FINAL']:raw.setdefault(tag,[]).append(parsed(line))
        if line.startswith(('BRIDGE_ERROR','CLOSE_FAILURE')):errors.append(line.rstrip())
r=raw['BRIDGE_RESULT'][0];hot=raw['HOT_FINAL'][0];scope=raw['SCOPE'][0];owners=raw.get('OWNERS_BARRIER',[]);physical=raw.get('PHYSICAL_BARRIER',[]);owner=raw['COMPONENT_OWNER_FINAL'][-1];worker=raw['COMPONENT_WORKER_FINAL'][0]
check('actual_raw_equals_evidence',len(raw['BRIDGE_RESULT'])==len(raw['HOT_FINAL'])==len(raw['SCOPE'])==1 and r==e['result'] and hot==e['hot_final'] and scope==e['actual_scope'] and raw['COMPONENT_OWNER_FINAL']==e['component_owner_finals'] and raw['COMPONENT_WORKER_FINAL']==e['component_worker_finals'])
auto=e['automatic_instance'];warm=int(auto['warm_start_ns']);t0=int(auto['T0_ns']);t1=int(auto['T1_ns'])
check('warmup_failure_not_Ready_or_full_SLO',errors==['BRIDGE_ERROR real automatic warmup could not arm before fixed T0'] and raw.get('AUTOMATIC_INSTANCE')==[auto] and not raw.get('COHORT_CAPTURE') and not raw.get('HOT_CAPTURE') and e['capture'] is None and e['hot_capture'] is None and r['expected']==1200000 and r['seen']==r['sample_count']==0 and r['missing']==1200000 and r['p99_upper_ns']=='unavailable' and all(v==0 for v in hot.values()) and not e['native_original_gates_met'] and not e['formal_slo'])
check('original_fixed_boundaries_and_partial_auto_not_selected',auto['bound']==auto['worker_uuid_preserved']==1 and t0-warm==10000000000 and t1-t0==60000000000 and r['callback_total']==r['auto_applied'] and r['auto_due']-r['auto_applied']==r['pending_auto_debt'] and r['auto_admitted']>=r['auto_applied'])
check('original_scope_declared_not_completed',scope['normal_rooms']==1000 and scope['hot_rooms']==1 and scope['signed_players']==2002 and scope['measure_seconds']==60 and scope['formal_profile']==1 and e['guard_seconds']==300)
check('physical_two_owner_barriers',len(owners)==2 and len(physical)==1 and all(x['proven']==1 for x in owners+physical) and all(x[k]==1 for x in owners for k in ['authority_wal_closed','archive_closed']) and all(x[k]==0 for x in owners for k in ['controller_pending','store_pending']) and all(physical[0][k]==1 for k in ['authority_wal_closed','worker_a_wal_closed','worker_b_wal_closed']) and all(physical[0][k]==0 for k in ['worker_a_jobs','worker_b_jobs','worker_a_ops','worker_b_ops','worker_a_bytes','worker_b_bytes','worker_a_rpc','worker_b_rpc','worker_a_peers','worker_b_peers']))
check('natural_close_no_signal',e['native_exit']==3 and w['supervisor_rc']==outer['rc']==1 and w['sidecar_rc']==0 and not e['forced'] and not e['signals_sent'] and not e['ungraceful_close'] and e['native_physical_close_proven'] and r['physical_closed']==1 and not e['residual_processes'] and not w['observer_gaps'])
check('FD_threads_restored',e['fd_before']==e['fd_after'] and e['threads_before']==e['threads_after'] and r['fd_before']==r['fd_after'] and r['threads_before']==r['threads_after'])
ids=w['owned']+[e['native_identity']]+e['observed_processes']+e['observed_threads']+[outer['identity'],{'pid':outer['wrapper_pid'],'starttoken':int(outer['wrapper_starttoken']),'pgid':outer['wrapper_pgid']}];groups={int(x['pgid']) for x in ids};live=[]
for x in ids:
    now=proc(x['pid'])
    if now and now['starttoken']==x['starttoken']:live.append(now)
for p in Path('/proc').iterdir():
    if p.name.isdecimal():
        now=proc(int(p.name))
        if now and now['pgid'] in groups:live.append(now)
check('independent_PID_TID_PGID_gone',bool(ids) and not live)
rs=csvrows(RUN/'state/resources.csv');active=[x for x in rs if int(x['owner_generation'])==worker['owner_generation'] and int(x['coordinator_counter_available'])==1];fields=['coordinator_data_credit_bytes','coordinator_data_credit_peak','coordinator_data_byte_rejected']
resources={'all_CSV_sample_count':len(rs),'all_CSV_sampled_RSS_peak_KiB':peak(rs,'rss_kb'),'all_CSV_sampled_VmHWM_peak_KiB':peak(rs,'hwm_kb'),'all_CSV_sampled_FD_peak':peak(rs,'fd'),'all_CSV_sampled_internal_RPC_peer_peak':peak(rs,'worker_a_peers','worker_b_peers'),'native_footer_peak_rss_kb':r['peak_rss_kb'],'native_footer_peak_fd':r['peak_fd'],'footer_CSV_equality_required':False,'footer_note':'Footer peak observation phase may not include this failed warmup interval; no equality or causal claim.','public_Gateway_connections':None,'sampled_maxima_are_lower_bounds':True,'active_gen_Co_available_sample_count':len(active),'active_gen_Co_available_RSS_peak_KiB':peak(active,'rss_kb'),'active_gen_Co_available_FD_peak':peak(active,'fd'),'active_gen_Co_available_internal_RPC_peer_peak':peak(active,'worker_a_peers','worker_b_peers'),'global_resource_note':'RSS/FD are process-wide independent of Co counter availability; both full CSV and active-generation qualified subsets are shown.'}
credit={'active_owner_generation':worker['owner_generation'],'availability_field':'coordinator_counter_available','qualified_samples':len(active),'sampled_peaks':{k:peak(active,k) for k in fields},'owner_final':owner,'worker_final':worker,'not_RSS_or_HOT_classification':True,'unavailable_numeric_zeros_are_not_observations':True}
check('credit_cumulative_peak_rejected_monotonic_active_generation',all(all(int(b[k])>=int(a[k]) for a,b in zip(active,active[1:])) for k in fields[1:]))
check('actual_capacity_model',scope['coordinator_max_inflight']==512 and scope['coordinator_max_batch']==512 and scope['coordinator_data_action_cap']==1024 and scope['coordinator_control_action_cap']==512 and scope['coordinator_total_action_cap']==1536 and len(raw.get('CAPACITY_CONFIG',[]))==2 and all(x['coordinator_data_bytes']==1073741824 for x in raw['CAPACITY_CONFIG']))
check('credit_sampled_bound_and_final_zero',bool(active) and all(0<=int(x[fields[0]])<=int(x[fields[1]])<=1073741824 for x in active) and owner['owner_generation']==worker['owner_generation']==2 and owner['coordinator_present']==worker['coordinator_observed']==worker['data_credit_observed']==1 and owner['data_credit_bytes']==worker['data_credit_bytes']==0 and 0<=owner['data_credit_peak']==worker['data_credit_peak']<=1073741824)
credit['by_generation']=[]
for g in sorted({int(x['owner_generation']) for x in rs}):
    aa=[x for x in rs if int(x['owner_generation'])==g and int(x['coordinator_counter_available'])==1]
    credit['by_generation'].append({'owner_generation':g,'available_samples':len(aa),'sampled_peaks':{k:peak(aa,k) for k in fields}})
    check('credit_bound_generation_'+str(g),all(0<=int(x[fields[0]])<=int(x[fields[1]])<=1073741824 for x in aa))
    check('credit_monotonic_generation_'+str(g),all(all(int(b[k])>=int(a[k]) for a,b in zip(aa,aa[1:])) for k in fields[1:]))
check('all_owner_final_credits_zero',all(x['data_credit_bytes']==0 and 0<=x['data_credit_peak']<=1073741824 for x in raw['COMPONENT_OWNER_FINAL']))
check('actual_outer_resources_restored',outer['wrapper_resources_before']==outer['wrapper_resources_after'] and set(outer['wrapper_resources_before'])=={'fd','threads'})
check('actual_runner_identity_and_exit_aliases',outer['runner_pid']==outer['identity']['pid'] and int(outer['runner_starttoken'])==int(outer['identity']['starttoken']) and outer['runner_pgid']==outer['identity']['pgid'] and outer['exit_code']==outer['rc']==w['supervisor_rc'] and outer['runner_proc_gone'])
check('actual_outer_driver_and_runner_gone',proc(outer['wrapper_pid']) is None and proc(outer['runner_pid']) is None)
check('outer_log_hash_binding',sha(outer['log'])==outer['log_sha256'] and outer['binding']['source_commit']==COMMIT and outer['binding']['build_evidence_sha256']==EXPECTED[BUILD] and outer['binding']['ELF_sha256']==build['ELF_sha'])
timex=csvrows(CLOCK/'timex.csv');sn=[x for x in timex if x['event']=='snapshot'];term=[x for x in timex if x['event']=='terminal'];n=e['native_identity'];check('mode0_observer_closed',bool(sn) and all(int(x['requested_modes'])==int(x['errno'])==0 and int(x['pid'])==int(x['tgid'])==n['pid'] and int(x['starttoken'])==n['starttoken'] for x in sn) and len(term)==1 and term[0]['reason']=='identity_gone')
run=RUN;clock=CLOCK;rows=csvrows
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
check('all_original_inputs_unchanged',before=={str(p):sha(p) for p in inputs})
audit={'status':'WARMUP_FAILURE_AUDIT_COMPLETE' if all(checks.values()) else 'WARMUP_FAILURE_AUDIT_GAPS_PRESERVED','source_commit':COMMIT,'checks':checks,'issues':[k for k,v in checks.items() if not v],'input_sha256':before,'audit_script_sha256':sha(__file__),'pins':{'actual_count':len(pins),'independently_rehashed_count':len(pins),'mismatches':mismatches},'attempt':'AUTOMATIC_WARMUP_ARM_FAILURE_BEFORE_MEASUREMENT','planned_fixed_T0':t0,'planned_fixed_T1':t1,'measurement_started':False,'normal_selected':0,'P99':None,'HOT_workload':'NOT_STARTED; zero footer is not a completed6M conservation result','full_SLO_measured':False,'Day35_passed':False,'error_lines':errors,'raw_normal_result':r,'raw_HOT_footer':hot,'raw_scope':scope,'resources':resources,'credit_observations':credit,'clock_analysis':clock_analysis,'clock_phase_labels':'Overlap labels locate samples against original PLANNED boundaries only; a post-T0 close sample does not prove the measurement armed.','partial_auto_progress_not_selected':{k:r[k] for k in ['collector_errors','callback_total','auto_applied','auto_due','auto_admitted','pending_auto_debt']},'component_owner_finals_all_generations':raw['COMPONENT_OWNER_FINAL'],'barriers':{'OWNERS_BARRIER':owners,'PHYSICAL_BARRIER':physical},'closure':{'recorded_birth_identities':ids,'live_owned':live,'outer_resource_scope':outer['resource_scope'],'outer_driver_resources_before_after':[outer['wrapper_resources_before'],outer['wrapper_resources_after']],'outer_driver_identity':{'pid':outer['wrapper_pid'],'starttoken':outer['wrapper_starttoken'],'pgid':outer['wrapper_pgid']},'actual_runner_identity':outer['identity'],'native_fd_thread_before_after':[[r['fd_before'],r['threads_before']],[r['fd_after'],r['threads_after']]],'observer_terminal':term},'limits':['Single component PID/two Worker objects/internalRPC; no publicGateway or real multiprocess acceptance.','No heap leak proof, exact rejection attribution, causal storage/clock claim, or inferred missing phases.','Original complete auditor remains immutable and was not executed: planned T0/T1 exist, but actual measurement capture phases are absent.']}
out.write_text(json.dumps(audit,indent=2)+'\n');print(json.dumps({'audit':str(out),'sha256':sha(out),'status':audit['status'],'issues':audit['issues'],'resources':resources,'credit':credit,'all_owned_gone':checks['independent_PID_TID_PGID_gone']},indent=2));raise SystemExit(0 if all(checks.values()) else 1)

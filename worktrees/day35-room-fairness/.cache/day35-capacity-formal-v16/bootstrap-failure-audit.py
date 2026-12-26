#!/usr/bin/env python3
"""Audit one terminal bootstrap failure; never runs business code or modifies raw evidence."""
from pathlib import Path
import argparse,csv,hashlib,json,subprocess
ROOT=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');BASE=Path(__file__).resolve().parent
COMMIT='d0f3eb4c44dc4071e65f82cb61e3c9ebf03b5d8b'
RUN=BASE/'supervised-formal-v16-20261107-085050';CLOCK=BASE/'clock-launch-v16-20261107-085050';OUTER=BASE/'formal-launch-20261107-085050-124836/launch.json';BUILD=BASE/'completion-124587/evidence.json'
EXPECTED={RUN/'evidence.json':'f51555f7c767b4feaef8e09fa01b913db6c931bf965672c5100924649bedd53a',CLOCK/'evidence.json':'2b154f67689eda6d431ce2e40adc3386069f317b19246fbd386097445056ca96',OUTER:'b3cd188aed2e0ccdd787d7e5f601fc2801eb03ed4bec303b460ecc2ee8006582',BUILD:'187c64142adbe9b5e0ff340773cd40bdd8096d38774aaeecfba37c0f00636045',BASE/'offline-audit-v16.py':'51cab94be370af11b4f7066eadce9a5e7fa3d6e7505c393c3306b5699b3fb58a'}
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
assert e['native_exit']==3 and not e['raw_files_may_still_grow'] and e['all_processes_gone'] and e['all_threads_gone'] and e['group_gone'] and w['all_owned_gone'] and outer['state']=='TERMINAL','No reading growing run'
out=RUN/'bootstrap-failure-audit.json';assert not out.exists(),'Never overwrite prior audit'
inputs=list(EXPECTED)+[RUN/x for x in e['raw_files']]+[RUN/'state/resources.csv',CLOCK/'timex.csv',CLOCK/'supervisor-output.log',CLOCK/'sidecar-output.log',Path(outer['stdout'])];before={str(p):sha(p) for p in inputs};checks={}
def check(k,v):checks[k]=bool(v)
head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip();clean=not subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=ROOT,text=True).strip();check('source_current_clean',head==COMMIT==e['source_commit']==w['source_commit']==build['source_commit'] and clean)
check('actual_build_ELF',build['status']=='BUILT_NOT_RUN' and e['actual_build_evidence_sha']==EXPECTED[BUILD] and build['ELF_sha']==e['actual_ELF_sha']=='209469d9170aa28ab78eb7ee11e76fdfad597d6ddc15d4b656b85cd6fd860777' and sha(build['ELF'])==build['ELF_sha'])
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
r=raw['BRIDGE_RESULT'][0];hot=raw['HOT_FINAL'][0];scope=raw['SCOPE'][0];owners=raw.get('OWNERS_BARRIER',[]);physical=raw.get('PHYSICAL_BARRIER',[]);owner=raw['COMPONENT_OWNER_FINAL'][0];worker=raw['COMPONENT_WORKER_FINAL'][0]
check('actual_raw_equals_evidence',len(raw['BRIDGE_RESULT'])==len(raw['HOT_FINAL'])==len(raw['SCOPE'])==1 and r==e['result'] and hot==e['hot_final'] and scope==e['actual_scope'] and raw['COMPONENT_OWNER_FINAL']==e['component_owner_finals'] and raw['COMPONENT_WORKER_FINAL']==e['component_worker_finals'])
check('bootstrap_failure_not_full_SLO',errors==['BRIDGE_ERROR real Ready cutoff was not acknowledged'] and not raw.get('AUTOMATIC_INSTANCE') and not raw.get('COHORT_CAPTURE') and not raw.get('HOT_CAPTURE') and e['automatic_instance'] is None and e['capture'] is None and e['hot_capture'] is None and r['expected']==1200000 and r['seen']==r['sample_count']==r['callback_total']==0 and r['missing']==1200000 and r['p99_upper_ns']=='unavailable' and all(v==0 for v in hot.values()) and not e['native_original_gates_met'] and not e['formal_slo'])
check('original_scope_declared_not_completed',scope['normal_rooms']==1000 and scope['hot_rooms']==1 and scope['signed_players']==2002 and scope['measure_seconds']==60 and scope['formal_profile']==1 and e['guard_seconds']==300)
check('physical_bootstrap_barriers',len(owners)==len(physical)==1 and owners[0]['proven']==physical[0]['proven']==1 and all(owners[0][k]==1 for k in ['authority_wal_closed','archive_closed']) and all(owners[0][k]==0 for k in ['controller_pending','store_pending']) and all(physical[0][k]==1 for k in ['authority_wal_closed','worker_a_wal_closed','worker_b_wal_closed']) and all(physical[0][k]==0 for k in ['worker_a_jobs','worker_b_jobs','worker_a_ops','worker_b_ops','worker_a_bytes','worker_b_bytes','worker_a_rpc','worker_b_rpc','worker_a_peers','worker_b_peers']))
check('natural_close_no_signal',e['native_exit']==3 and w['supervisor_rc']==outer['exit_code']==1 and w['sidecar_rc']==0 and not e['forced'] and not e['signals_sent'] and not e['ungraceful_close'] and e['native_physical_close_proven'] and r['physical_closed']==1 and not e['residual_processes'] and not w['observer_gaps'])
check('FD_threads_restored',e['fd_before']==e['fd_after'] and e['threads_before']==e['threads_after'] and r['fd_before']==r['fd_after'] and r['threads_before']==r['threads_after'] and outer['wrapper_resources_before']==outer['wrapper_resources_after'])
ids=w['owned']+[e['native_identity']]+e['observed_processes']+e['observed_threads']+[{'pid':outer['runner_pid'],'starttoken':int(outer['runner_starttoken']),'pgid':outer['runner_pgid']}];groups={int(x['pgid']) for x in ids};live=[]
for x in ids:
    now=proc(x['pid'])
    if now and now['starttoken']==x['starttoken']:live.append(now)
for p in Path('/proc').iterdir():
    if p.name.isdecimal():
        now=proc(int(p.name))
        if now and now['pgid'] in groups:live.append(now)
check('independent_PID_TID_PGID_gone',bool(ids) and not live and proc(outer['wrapper_pid']) is None and proc(outer['runner_pid']) is None and outer['runner_proc_gone'])
rs=csvrows(RUN/'state/resources.csv');active=[x for x in rs if int(x['owner_generation'])==1 and int(x['coordinator_counter_available'])==1];fields=['coordinator_data_credit_bytes','coordinator_data_credit_peak','coordinator_data_byte_rejected']
resources={'all_CSV_sample_count':len(rs),'all_CSV_sampled_RSS_peak_KiB':peak(rs,'rss_kb'),'all_CSV_sampled_VmHWM_peak_KiB':peak(rs,'hwm_kb'),'all_CSV_sampled_FD_peak':peak(rs,'fd'),'all_CSV_sampled_internal_RPC_peer_peak':peak(rs,'worker_a_peers','worker_b_peers'),'native_footer_peak_rss_kb':r['peak_rss_kb'],'native_footer_peak_fd':r['peak_fd'],'footer_CSV_equality_required':False,'footer_note':'Footer peak observation phase may not include this failed bootstrap interval; no equality or causal claim.','public_Gateway_connections':None,'sampled_maxima_are_lower_bounds':True,'gen1_Co_available_sample_count':len(active),'gen1_Co_available_RSS_peak_KiB':peak(active,'rss_kb'),'gen1_Co_available_FD_peak':peak(active,'fd'),'gen1_Co_available_internal_RPC_peer_peak':peak(active,'worker_a_peers','worker_b_peers'),'global_resource_note':'RSS/FD are process-wide independent of Co counter availability; both full CSV and active-generation qualified subsets are shown.'}
credit={'active_owner_generation':1,'availability_field':'coordinator_counter_available','qualified_samples':len(active),'sampled_peaks':{k:peak(active,k) for k in fields},'owner_final':owner,'worker_final':worker,'not_RSS_or_HOT_classification':True,'unavailable_numeric_zeros_are_not_observations':True}
check('credit_cumulative_peak_rejected_monotonic_gen1',all(all(int(b[k])>=int(a[k]) for a,b in zip(active,active[1:])) for k in fields[1:]))
check('actual_capacity_model',scope['coordinator_max_inflight']==512 and scope['coordinator_max_batch']==512 and scope['coordinator_data_action_cap']==1024 and scope['coordinator_control_action_cap']==512 and scope['coordinator_total_action_cap']==1536 and len(raw.get('CAPACITY_CONFIG',[]))==1 and raw['CAPACITY_CONFIG'][0]['coordinator_data_bytes']==1073741824)
check('credit_sampled_bound_and_final_zero',bool(active) and all(0<=int(x[fields[0]])<=int(x[fields[1]])<=1073741824 for x in active) and owner['owner_generation']==worker['owner_generation']==1 and owner['coordinator_present']==worker['coordinator_observed']==worker['data_credit_observed']==1 and owner['data_credit_bytes']==worker['data_credit_bytes']==0 and 0<=owner['data_credit_peak']==worker['data_credit_peak']<=1073741824)
timex=csvrows(CLOCK/'timex.csv');sn=[x for x in timex if x['event']=='snapshot'];term=[x for x in timex if x['event']=='terminal'];n=e['native_identity'];check('mode0_observer_closed',bool(sn) and all(int(x['requested_modes'])==int(x['errno'])==0 and int(x['pid'])==int(x['tgid'])==n['pid'] and int(x['starttoken'])==n['starttoken'] for x in sn) and len(term)==1 and term[0]['reason']=='identity_gone')
check('all_original_inputs_unchanged',before=={str(p):sha(p) for p in inputs})
audit={'status':'BOOTSTRAP_FAILURE_AUDIT_COMPLETE' if all(checks.values()) else 'BOOTSTRAP_FAILURE_AUDIT_GAPS_PRESERVED','source_commit':COMMIT,'checks':checks,'issues':[k for k,v in checks.items() if not v],'input_sha256':before,'audit_script_sha256':sha(__file__),'pins':{'actual_count':len(pins),'independently_rehashed_count':len(pins),'mismatches':mismatches},'attempt':'BOOTSTRAP_FAILURE_BEFORE_AUTOMATIC_MEASUREMENT','T0':None,'T1':None,'normal_selected':0,'P99':None,'HOT_workload':'NOT_STARTED; zero footer is not a completed6M conservation result','full_SLO_measured':False,'Day35_passed':False,'error_lines':errors,'raw_normal_result':r,'raw_HOT_footer':hot,'raw_scope':scope,'resources':resources,'credit_observations':credit,'barriers':{'OWNERS_BARRIER':owners,'PHYSICAL_BARRIER':physical},'closure':{'recorded_birth_identities':ids,'live_owned':live,'wrapper_fd_thread_before_after':[outer['wrapper_resources_before'],outer['wrapper_resources_after']],'native_fd_thread_before_after':[[r['fd_before'],r['threads_before']],[r['fd_after'],r['threads_after']]],'observer_terminal':term},'limits':['Single component PID/two Worker objects/internalRPC; no publicGateway or real multiprocess acceptance.','No heap leak proof, exact rejection attribution, causal storage/clock claim, or inferred missing phases.','Original complete auditor remains immutable and was not executed on missing T0/T1.']}
out.write_text(json.dumps(audit,indent=2)+'\n');print(json.dumps({'audit':str(out),'sha256':sha(out),'status':audit['status'],'issues':audit['issues'],'resources':resources,'credit':credit,'all_owned_gone':checks['independent_PID_TID_PGID_gone']},indent=2));raise SystemExit(0 if all(checks.values()) else 1)

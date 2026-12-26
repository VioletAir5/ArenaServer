#!/usr/bin/env python3
"""Diagnostic-only ae4 J256 reused Release ELF with owned-target perf/MONO observers.
Original supervisor/workload/gates unchanged; overhead unmeasured, never SLO.
No build or offline decode. Root must bind and authorize this one profile separately.
"""
from pathlib import Path
import argparse,datetime,hashlib,json,os,selectors,signal,subprocess,sys,time,traceback
D=Path(__file__).resolve().parent
C=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-j256-derived-formal-v25')
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=argparse.ArgumentParser();a.add_argument('--commit',required=True);a.add_argument('--build-dir',required=True,type=Path);args=a.parse_args()
observer=json.loads((D/'observerplan.json').read_text())
assert observer['status']=='ROOT_APPROVED_SINGLE_DIAGNOSTIC_PROFILE' and observer['approvedRun'] is True,'Root single diagnostic profile grant required'
assert all(observer[k] for k in ['expected_build_dir','capacity_plan_sha','build_evidence_sha','ELF_sha','bound_observer_sha','root_runtime_review_path','root_runtime_review_sha']),'NULL future execution bindings are not executable'
assert observer['diagnostic_only'] is True and observer['formal_slo'] is False and observer['overhead_unmeasured'] is True
assert sha(observer['root_runtime_review_path'])==observer['root_runtime_review_sha']
plan=json.loads((C/'plan.json').read_text());build=args.build_dir.resolve();built=json.loads((build/'evidence.json').read_text())
qualification=json.loads(Path(observer['origin_qualification']['path']).read_text())
assert sha(observer['origin_qualification']['path'])==observer['origin_qualification']['sha256']
assert qualification['source_commit']==args.commit and qualification['qualified_available_project_object_origins']==53
assert qualification['actual_extracted_project_AR_members']==35 and qualification['actual_direct_helper_objects']==1 and qualification['actual_project_link_origins']==36
assert args.commit==plan['source_commit']==built['source_commit']
assert built['status']=='BUILT_NOT_RUN' and built['plan_sha']==sha(C/'plan.json')
assert built['all_repo_objects_from_fresh_build'] and built['source_stable'] and not built['forced'] and not built['business_run']
assert built['actual_current_compile_executions']==1 and built['current_production_TU_count']==0 and built['current_new_helper_TU_count']==1 and built['current_linked_TU_count']==1 and built['unlinked_new_service_TU_count']==0
assert built['retained_compatible_TU_count']==52 and len(built['objects'])==len(built['compile_rows'])==53
# Legacy53 labels enumerate AVAILABLE origins; actual selected35AR+directhelper1=36 per sealed qualification. This profile compiles zero TUs.
assert args.commit==observer['expected_commit'] and str(build)==observer['expected_build_dir']
assert sha(C/'plan.json')==observer['capacity_plan_sha'] and sha(build/'evidence.json')==observer['build_evidence_sha'] and built['ELF_sha']==observer['ELF_sha']
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=plan['root'],text=True).strip()==args.commit and not subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=plan['root'],text=True).strip()
assert sha(built['ELF'])==built['ELF_sha']
bound=json.loads((C/'observer-plan.json').read_text());assert sha(C/'observer-plan.json')==observer['bound_observer_sha']
assert args.commit==bound['source_commit'] and str(build)==bound['approved_build_dir']
assert sha(build/'evidence.json')==bound['approved_build_evidence_sha'] and built['ELF_sha']==bound['approved_ELF_sha']
for p,v in plan['prepared_files'].items():assert sha(C/p)==v,p
assert sha(observer['perf_path'])==observer['perf_sha']
assert sha(C/'clock-sidecar.py')==observer['clock_sidecar_sha']
assert sha(__file__)==observer['wrapper_sha']
assert bound['guard_seconds']==300 and bound['profiles']['formal']==observer['expected_formal_profile']
assert sha(C/'managed-hot-entry.cpp')==observer['helper_sha']
for p,h in plan['pins'].items():assert sha(p)==h,p
O=D/('perf-j256-rpc-latency-mono-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));O.mkdir()
E={'status':'PREFLIGHT','source_commit':args.commit,'build':str(build),'formal_slo':False,'diagnostic_only':True,'instrumentation_overhead_unmeasured':True,'native_signals_from_wrapper':[],'owned_children':[],'observer_gaps':[],'profile_partial':False,'decode_performed':False,'requested_perf_clockid':'mono','perf_clock_domain_verified':False,'actual_build_evidence_sha':observer['build_evidence_sha'],'actual_ELF_sha':observer['ELF_sha'],'capacity_plan_sha':observer['capacity_plan_sha'],'qualified_available_project_origins':53,'actual_project_link_origins':36,'actual_selected_project_AR_members':35,'actual_direct_helper_objects':1,'profile_compile_executions':0,'baseline_build_compile_executions':1,'baseline_retained_available_production_origins':52,'helper_recompiled_for_profile':False,'legacy_origin_semantics':'53 qualified AVAILABLE origins include17unextracted members; actual link35AR+1helper=36. Entire existing V25 ELF reused without any compilation.'}
readonly_sources={str(source):sha(source) for source in [C/'supervise.py',C/'clock-sidecar.py',C/'plan.json',C/'observer-plan.json',D/'observerplan.json',Path(__file__),Path(observer['origin_qualification']['path'])]}
E['readonly_observer_sources_before']=readonly_sources
perf=clock=supervisor=None;native=None;perf_id=clock_id=None;perf_log=clock_log=None

def save():(O/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def info(pid):
 try:
  p=Path('/proc',str(pid));stat=(p/'stat').read_text();f=stat[stat.rindex(')')+2:].split();status=(p/'status').read_text().splitlines()
  return {'pid':pid,'tgid':int(next(s.split()[1] for s in status if s.startswith('Tgid:'))),'pgid':int(f[2]),'sid':int(f[3]),'ppid':int(f[1]),'starttoken':int(f[19]),'exe':str((p/'exe').resolve())}
 except (FileNotFoundError,ProcessLookupError):return None
def same(x):
 n=info(x['pid']);return bool(n and n['tgid']==x['tgid'] and n['starttoken']==x['starttoken'])
def own(p,role):
 x=info(p.pid);assert x and x['pid']==x['tgid']==x['pgid']==x['sid']==p.pid
 x['role']=role;E['owned_children'].append(x);return x

def start_observers(message):
 global native,perf,clock,perf_id,clock_id,perf_log,clock_log
 assert native is None
 assert message['pid']==message['tgid']
 n=info(message['pid']);assert n and n['pid']==n['tgid']==message['pid'] and n['pgid']==n['sid']==n['pid']
 assert int(message['starttoken'])==n['starttoken'],'RUNNING birth token differs from current owned native'
 assert n['ppid']==supervisor.pid,'Native is not this owned supervisor direct child'
 assert message['exe']==n['exe']==str(Path(built['ELF']).resolve())
 assert Path(message['out']).resolve().parent==C and Path(message['out']).name.startswith('supervised-formal-v25-')
 # The only attach PID comes from THIS Popen supervisor's newly-created native.
 native={**n,'role':'native_owned_by_this_supervisor'};E['owned_children'].append(native)
 E['native_RUNNING_message']=message;E['native_identity_verified_mono_ns']=time.monotonic_ns()
 argv=[observer['perf_path'],'record','--clockid','mono','-e','cpu-clock:u','-F','99','--call-graph','dwarf,8192','-m','64','--max-size=256M','-o',str(O/'perf.data'),'-p',str(n['pid'])]
 assert same(native)
 perf_log=(O/'perf-record.log').open('w');before=time.monotonic_ns()
 perf=subprocess.Popen(argv,stdout=perf_log,stderr=subprocess.STDOUT,start_new_session=True)
 perf_id=own(perf,'owned_perf_recorder');after=time.monotonic_ns()
 E.update(perf_argv=argv,perf_start_bracket_ns=[before,after])
 side=[sys.executable,str(C/'clock-sidecar.py'),'--pid',str(n['pid']),'--starttoken',str(n['starttoken']),'--out',str(O/'timex.csv'),'--max-seconds','310','--interval','0.5']
 clock_log=(O/'clock-sidecar.log').open('w');clock=subprocess.Popen(side,stdout=clock_log,stderr=subprocess.STDOUT,start_new_session=True)
 clock_id=own(clock,'owned_clock_sidecar');E['sidecar_argv']=side;save()

def observe_recorder():
 if perf and perf.poll() is not None and 'perf_observed_exit_mono_ns' not in E:
  E['perf_observed_exit_mono_ns']=time.monotonic_ns();E['perf_rc']=perf.returncode
  if native and same(native):
   E['profile_partial']=True;E['profile_partial_reason']='recorder_exited_while_native_still_alive; cap_or_failure; inspect raw recorder log'
  save()
try:
 argv=[sys.executable,str(C/'supervise.py'),'--commit',args.commit,'--profile','formal','--build-dir',str(build)]
 with (O/'supervisor-output.log').open('w') as log:
  supervisor=subprocess.Popen(argv,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1,start_new_session=True)
  sid=own(supervisor,'owned_original_gate_supervisor');E['supervisor_argv']=argv;save()
  selector=selectors.DefaultSelector();selector.register(supervisor.stdout,selectors.EVENT_READ)
  while True:
   observe_recorder()
   ready=selector.select(.25)
   if not ready:
    if supervisor.poll() is not None:break
    continue
   line=supervisor.stdout.readline()
   if not line:
    if supervisor.poll() is not None:break
    continue
   log.write(line);log.flush();print(line,end='',flush=True)
   try:m=json.loads(line)
   except ValueError:continue
   if m.get('status')=='RUNNING':
    try:start_observers(m)
    except Exception as error:E['observer_gaps'].append('observer_start:'+repr(error));E['profile_partial']=True;save()
   if 'out' in m and m.get('status') not in ['RUNNING']:
    E['supervised_out']=m['out']
  selector.close();E['supervisor_rc']=supervisor.wait()
 if native:E['native_gone_after_supervisor']=not same(native)
 if perf:
  try:E['perf_rc']=perf.wait(timeout=3)
  except subprocess.TimeoutExpired:
   if same(perf_id):
    E['perf_signal']={'signal':'SIGINT','pid':perf.pid,'verified_starttoken':perf_id['starttoken'],'mono_ns':time.monotonic_ns()}
    try:os.kill(perf.pid,signal.SIGINT)
    except ProcessLookupError:E['perf_SIGINT_raced_natural_exit']=True
   try:E['perf_rc']=perf.wait(timeout=3)
   except subprocess.TimeoutExpired:E['observer_gaps'].append('owned_perf_did_not_exit_after_SIGINT')
  E.setdefault('perf_observed_exit_mono_ns',time.monotonic_ns())
  if E.get('perf_rc') not in [0,-signal.SIGINT,130]:E['observer_gaps'].append('perf_rc:'+str(E.get('perf_rc')))
 else:E['observer_gaps'].append('no_perf_recorder_started')
 if clock:
  try:E['sidecar_rc']=clock.wait(timeout=3)
  except subprocess.TimeoutExpired:E['observer_gaps'].append('clock_sidecar_exit_timeout')
 if (O/'perf.data').exists():
  E['perf_data_bytes']=(O/'perf.data').stat().st_size
  if not 0<E['perf_data_bytes']<=260*1024*1024:E['observer_gaps'].append('perf_data_outside_accept_size')
 if 'supervised_out' in E:
  se=json.loads((Path(E['supervised_out'])/'evidence.json').read_text());E['original_supervisor_status']=se.get('status');E['original_result']=se.get('result');E['original_hot_final']=se.get('hot_final');E['original_forced']=se.get('forced')
  E['automatic_instance']=se.get('automatic_instance')
  E['original_cohort_capture']=se.get('capture');E['original_hot_capture']=se.get('hot_capture')
  if E['automatic_instance']:
   E['declared_measurement_MONO_ns']={k:E['automatic_instance'][k] for k in ['warm_start_ns','T0_ns','T1_ns']}
   E['measurement_clock_source']='native AUTOMATIC_INSTANCE; capture records retained separately; perf mapping pending actualclock verification'
 E['owned_identities_gone']={x['role']:not same(x) for x in E['owned_children']}
 if not all(E['owned_identities_gone'].values()):E['observer_gaps'].append('owned_identity_still_alive')
 E['original_native_gates_are_not_profile_acceptance']=True
 E['formal_slo']=False;E['diagnostic_only']=True;E['instrumentation_overhead_unmeasured']=True
 E['status']='PROFILE_DIAGNOSTIC_TERMINAL_ORIGINAL_GATES_PRESERVED'
except Exception as error:
 E.update(status='OBSERVER_WRAPPER_GAP_PRESERVED',error=repr(error));(O/'error.log').write_text(traceback.format_exc())
finally:
 # Never signal the business native or its supervisor here.
 # Only bounded observer cleanup, with exact owned identity checks.
 if perf and perf.poll() is None and perf_id and same(perf_id):
  E['perf_cleanup_signal']={'signal':'SIGINT','pid':perf.pid,'starttoken':perf_id['starttoken']}
  try:os.kill(perf.pid,signal.SIGINT)
  except ProcessLookupError:E['perf_cleanup_SIGINT_raced_natural_exit']=True
  try:perf.wait(timeout=3)
  except subprocess.TimeoutExpired:E['observer_gaps'].append('perf_cleanup_pending_Root_attention')
 if clock and clock.poll() is None and clock_id and same(clock_id):
  E['clock_cleanup_signal']={'signal':'SIGTERM','pid':clock.pid,'starttoken':clock_id['starttoken']}
  try:os.kill(clock.pid,signal.SIGTERM)
  except ProcessLookupError:E['clock_cleanup_TERM_raced_natural_exit']=True
  try:clock.wait(timeout=3)
  except subprocess.TimeoutExpired:E['observer_gaps'].append('clock_cleanup_pending_Root_attention')
 if perf_log:perf_log.close()
 if clock_log:clock_log.close()
 E['final_owned_gone']={x['role']:not same(x) for x in E['owned_children']}
 E['final_owned_group_members']=[]
 groups={x['pgid'] for x in E['owned_children']}
 for p in Path('/proc').iterdir():
  if not p.name.isdecimal():continue
  try:
   stat=(p/'stat').read_text().rsplit(')',1)[1].split()
   if int(stat[2]) not in groups:continue
   n=info(int(p.name))
   if n:E['final_owned_group_members'].append(n)
  except (FileNotFoundError,ProcessLookupError,PermissionError):continue
 if not all(E['final_owned_gone'].values()) or E['final_owned_group_members']:E['observer_gaps'].append('owned_identity_or_group_residue_requires_Root_attention')
 E['readonly_observer_sources_after']={}
 for path in readonly_sources:
  try:E['readonly_observer_sources_after'][path]=sha(path)
  except OSError:E['readonly_observer_sources_after'][path]=None
 if E['readonly_observer_sources_after']!=readonly_sources:E['observer_gaps'].append('readonly_observer_source_drift')
 E['formal_slo']=False;E['diagnostic_only']=True;E['instrumentation_overhead_unmeasured']=True
 save()
 print(json.dumps({'status':E['status'],'out':str(O),'supervisor_rc':E.get('supervisor_rc'),'profile_partial':E['profile_partial'],'observer_gaps':E['observer_gaps'],'final_owned_gone':E['final_owned_gone'],'diagnostic_only':True,'formal_slo':False,'instrumentation_overhead_unmeasured':True}),flush=True)
raise SystemExit(E.get('supervisor_rc',1) or (1 if E['observer_gaps'] else 0))

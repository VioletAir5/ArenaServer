#!/usr/bin/env python3
"""Unchanged J64 formal supervisor plus owned-target perf/read-only clock observers.
No offline decode is run. Root must authorize this diagnostic separately.
"""
from pathlib import Path
import argparse,csv,datetime,hashlib,json,os,selectors,signal,subprocess,sys,time,traceback
D=Path(__file__).resolve().parent
C=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-j64-capacity-formal-v19')
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=argparse.ArgumentParser();a.add_argument('--commit',required=True);a.add_argument('--build-dir',required=True,type=Path);args=a.parse_args()
plan=json.loads((C/'plan.json').read_text());build=args.build_dir.resolve();built=json.loads((build/'evidence.json').read_text());observer=json.loads((D/'observerplan-after-arm.json').read_text())
assert args.commit==plan['source_commit']==built['source_commit']
assert built['status']=='BUILT_NOT_RUN' and built['plan_sha']==sha(C/'plan.json')
assert built['all_repo_objects_from_fresh_build'] and built['source_stable'] and not built['forced'] and not built['business_run']
assert built['fresh_TU_count']==built['complete_linked_TUs']==53 and built['current_recompiled_TU_count']==1 and built['retained_compatible_TU_count']==52 and len(built['objects'])==53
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
O=D/('perf-after-arm-clock-mono-launch-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));O.mkdir()
E={'status':'PREFLIGHT','source_commit':args.commit,'build':str(build),'formal_slo':False,'diagnostic_only':True,'instrumentation_overhead_unmeasured':True,'native_signals_from_wrapper':[],'owned_children':[],'observer_gaps':[],'profile_partial':False,'decode_performed':False,'requested_perf_clockid':'mono','perf_clock_domain_verified':False,'actual_build_evidence_sha':observer['build_evidence_sha'],'actual_ELF_sha':observer['ELF_sha'],'capacity_plan_sha':observer['capacity_plan_sha'],'closure_current_TUs':1,'closure_retained_TUs':52,'closure_origin_TUs':53}
perf=clock=supervisor=None;native=None;perf_id=clock_id=None;perf_log=clock_log=None
watch_file=None;watch_buffer=b'';watch_header=None;watch_disabled=False;armed_rows=0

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
 assert Path(message['out']).resolve().parent==C and Path(message['out']).name.startswith('supervised-formal-v19-')
 # The only attach PID comes from THIS Popen supervisor's newly-created native.
 native={**n,'role':'native_owned_by_this_supervisor'};E['owned_children'].append(native)
 E['native_RUNNING_message']=message;E['native_identity_verified_mono_ns']=time.monotonic_ns()
 E['native_output']=message['out'];E['supervised_out']=message['out']
 E.update(perf_start_mode='AFTER_SUCCESSFUL_ARM_RESOURCE_ROW',bootstrap_profile_unavailable=True,warm_profile_partial_by_design=True,planned_measurement_coverage='UNVERIFIED_UNTIL_OFFLINE_CLOCK_AND_FIRST_SAMPLE_DECODE')
 side=[sys.executable,str(C/'clock-sidecar.py'),'--pid',str(n['pid']),'--starttoken',str(n['starttoken']),'--out',str(O/'timex.csv'),'--max-seconds','310','--interval','0.5']
 clock_log=(O/'clock-sidecar.log').open('w');clock=subprocess.Popen(side,stdout=clock_log,stderr=subprocess.STDOUT,start_new_session=True)
 clock_id=own(clock,'owned_clock_sidecar');E['sidecar_argv']=side;save()

def start_perf_after_arm(trigger):
 global perf,perf_id,perf_log
 assert native is not None and perf is None
 assert supervisor.poll() is None,'native_arm_seen_only_after_supervisor_exit'
 n=info(native['pid']);assert n and n['pid']==n['tgid']==n['pgid']==n['sid']==native['pid'] and n['starttoken']==native['starttoken'] and n['ppid']==supervisor.pid and n['exe']==native['exe']==str(Path(built['ELF']).resolve())
 E['perf_start_trigger']={**trigger,'observer_mono_ns':time.monotonic_ns()}
 argv=[observer['perf_path'],'record','--clockid','mono','-e','cpu-clock:u','-F','99','--call-graph','dwarf,8192','-m','64','--max-size=256M','-o',str(O/'perf.data'),'-p',str(n['pid'])]
 assert same(native)
 perf_log=(O/'perf-record.log').open('w');before=time.monotonic_ns()
 perf=subprocess.Popen(argv,stdout=perf_log,stderr=subprocess.STDOUT,start_new_session=True)
 perf_id=own(perf,'owned_perf_recorder');after=time.monotonic_ns()
 E.update(perf_argv=argv,perf_start_bracket_ns=[before,after])
 save()

def observe_armed():
 global watch_file,watch_buffer,watch_header,watch_disabled,armed_rows
 if watch_disabled or native is None:return
 try:
  if watch_file is None:
   path=(Path(E['native_output'])/'state/resources.csv').resolve()
   assert path.parent.parent==Path(E['native_output']).resolve() and path.parent.parent.parent==C
   try:fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
   except FileNotFoundError:return
   watch_file=os.fdopen(fd,'rb',buffering=0);E['armed_watch_path']=str(path)
  # Persistent FD advances only; never reread the growing native log.
  allowance=65536-len(watch_buffer);assert allowance>0,'armed_watch_buffer64KiB'
  block=watch_file.read(allowance);watch_buffer+=block
  while b'\n' in watch_buffer:
   line,_,watch_buffer=watch_buffer.partition(b'\n');assert len(line)<=8192,'armed_watch_row8KiB'
   if not line.strip():continue
   row=next(csv.reader([line.decode('utf-8')]))
   if watch_header is None:
    assert len(set(row))==len(row) and {'phase','mono_ns','owner_generation'}<=set(row)
    watch_header=row;continue
   assert len(row)==len(watch_header),'armed_watch_column_count'
   row=dict(zip(watch_header,row))
   if row['phase']!='armed':continue
   assert int(row['owner_generation'])==2,'armed_wrong_owner_generation'
   armed_rows+=1;E['armed_rows_seen']=armed_rows
   if armed_rows!=1:
    E['observer_gaps'].append('duplicate_armed_resource_row');E['profile_partial']=True;continue
   start_perf_after_arm({'phase':'armed','owner_generation':2,'resource_mono_ns':int(row['mono_ns']),'source':'this_verified_native/state/resources.csv'})
  assert len(watch_buffer)<=8192,'armed_watch_partial_row8KiB'
 except Exception as error:
  watch_disabled=True;E['observer_gaps'].append('armed_watch:'+repr(error));E['profile_partial']=True;save()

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
  sid=own(supervisor,'owned_formal_supervisor');E['supervisor_argv']=argv;save()
  selector=selectors.DefaultSelector();selector.register(supervisor.stdout,selectors.EVENT_READ)
  while True:
   observe_recorder();observe_armed()
   ready=selector.select(.1)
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
 observe_armed()
 if native:E['native_gone_after_supervisor']=not same(native)
 if armed_rows!=1:E['observer_gaps'].append('no_unique_successful_armed_row');E['profile_partial']=True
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
   E['first_sample_timestamp_UNAVAILABLE_UNTIL_OFFLINE_DECODE']=True
   E['required_offline_coverage_rule']='Verify actual attrs MONO; if first actual sample is later than originalT0, report partial measurement CPU coverage, never completed60s coverage from startbracket alone.'
   if E.get('perf_start_bracket_ns'):
    T0=int(E['automatic_instance']['T0_ns']);E['perf_start_bracket_relative_T0_ns']=[x-T0 for x in E['perf_start_bracket_ns']]
    if E['perf_start_bracket_ns'][0]>=T0:
     E['profile_partial']=True;E['planned_measurement_coverage']='PARTIAL_RECORDING_LAUNCHED_AT_OR_AFTER_FIXED_T0'
    elif E['perf_start_bracket_ns'][1]>=T0:E['planned_measurement_coverage']='UNVERIFIED_START_BRACKET_CROSSES_FIXED_T0'
   else:E['planned_measurement_coverage']='NO_PERF_RECORDING_STARTED'
 E['owned_identities_gone']={x['role']:not same(x) for x in E['owned_children']}
 if not all(E['owned_identities_gone'].values()):E['observer_gaps'].append('owned_identity_still_alive')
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
 if watch_file:watch_file.close()
 if watch_buffer:E['observer_gaps'].append('partial_resource_csv_tail_row_unparsed')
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
 save()
 print(json.dumps({'status':E['status'],'out':str(O),'supervisor_rc':E.get('supervisor_rc'),'profile_partial':E['profile_partial'],'observer_gaps':E['observer_gaps'],'final_owned_gone':E['final_owned_gone']}),flush=True)
raise SystemExit(E.get('supervisor_rc',1) or (1 if E['observer_gaps'] else 0))

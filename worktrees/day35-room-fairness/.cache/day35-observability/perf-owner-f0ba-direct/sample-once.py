from pathlib import Path
import argparse,csv,datetime,hashlib,json,os,re,signal,subprocess,time,traceback
from decode import record_structure,decode
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=Path(__file__).resolve().parent;plan=json.loads((c/'plan.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
ap=argparse.ArgumentParser();ap.add_argument('--run',action='store_true');args=ap.parse_args()
if not args.run:print(json.dumps({'state':'CACHE_ONLY_NOT_RUN','command':['python3',str(Path(__file__).resolve()),'--run']}));raise SystemExit(0)
o=c/('sample-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));o.mkdir();e={'state':'PREFLIGHT','out':str(o),'source_commit':plan['source_commit'],'runner_sha':sha(__file__),'plan_sha':sha(c/'plan.json'),'forced':False,'formal_slo':False};save=lambda:(o/'evidence.json').write_text(json.dumps(e,indent=2)+'\n');perf=reader=None;observed={}
def verify(values):
 for p,v in values.items():assert Path(p).is_file() and sha(p)==v,p

def info(pid):
 try:
  p=Path('/proc',str(pid));text=(p/'stat').read_text();words=text[text.rindex(')')+2:].split();status=(p/'status').read_text();return {'pid':pid,'tgid':int(re.search(r'^Tgid:\s+(\d+)',status,re.M)[1]),'ppid':int(words[1]),'pgid':int(words[2]),'starttoken':int(words[19]),'utime_ticks':int(words[11]),'stime_ticks':int(words[12]),'exe':str((p/'exe').resolve()),'comm':(p/'comm').read_text().strip()}
 except (OSError,ValueError,TypeError):return None

def family(pid):
 todo=[pid];seen=set()
 while todo:
  p=todo.pop()
  if p in seen:continue
  seen.add(p);row=info(p)
  if not row:continue
  key=str(p)+':'+str(row['starttoken']);observed.setdefault(key,row)
  try:tasks=list(Path('/proc',str(p),'task').iterdir())
  except OSError:continue
  for task in tasks:
   ti=info(int(task.name))
   if ti:observed.setdefault(str(ti['pid'])+':'+str(ti['starttoken']),ti)
   try:todo.extend(int(x) for x in (task/'children').read_text().split())
   except OSError:pass

def identity_gone(row):now=info(row['pid']);return now is None or now['starttoken']!=row['starttoken']
def group_gone(pid):
 try:os.killpg(pid,0);return False
 except ProcessLookupError:return True

def stable():
 verify(plan['immutable_files']);assert sha(__file__)==e['runner_sha'] and sha(c/'plan.json')==e['plan_sha'];assert not os.environ.get('LD_PRELOAD');assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=r,text=True).strip()==plan['source_commit'];assert not subprocess.check_output(['git','status','--porcelain'],cwd=r,text=True).strip();verify({str(r/p):v for p,v in parent['source_hashes'].items()});verify(parent['artifacts']);verify(plan['actual_archive_paths']);verify(plan['actual_DSOs'])

def one(text,prefix):
 lines=[x for x in text.splitlines() if x.startswith(prefix+' ')];assert len(lines)==1,(prefix,len(lines));return {k:int(v) if v.isdigit() else v for k,v in [t.split('=',1) for t in lines[0].split()[1:] if '=' in t]}

def stop_failed(process):
 if process and process.poll() is None:
  e['forced']=True;os.killpg(process.pid,signal.SIGTERM)
  try:process.wait(timeout=5)
  except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait()
try:
 parent=json.loads(Path(plan['parent_evidence']).read_text());assert parent['source_commit']==plan['source_commit'] and 'terminal' in parent['stage'].lower() and not parent['forced'] and parent['pid_gone'] and parent['physical_closed'];assert len(parent['artifacts'])==1217 and len(parent['source_hashes'])==326;assert {Path(p).name:v for p,v in plan['actual_archive_paths'].items()}==parent['new_archive_hashes'];stable()
 e['parent_evidence']=plan['parent_evidence'];e['parent_evidence_sha']=sha(plan['parent_evidence']);e['closure_counts']={'parent_sources':326,'parent_artifacts':1217,'actual_ABI_archives':len(plan['actual_archive_paths']),'DSOs':len(plan['actual_DSOs'])};e['fd_before']=len(list(Path('/proc/self/fd').iterdir()));e['threads_before']=len(list(Path('/proc/self/task').iterdir()));state=o/'measurement';state.mkdir();data=o/'perf.data'
 with (c/'once.claim').open('x') as claim:claim.write(str(o)+'\n')
 av=['/usr/local/bin/perf','record','--no-buildid','--no-buildid-cache','--no-inherit','-e','cycles:u','-F','199','--clockid','mono','--call-graph','dwarf,8192','-o',str(data),'--',plan['helper_ELF'],str(state)];e['perf_command']=av;e['state']='DIRECT_PERF_HELPER_RUNNING';save()
 with (o/'native.log').open('w') as stdout,(o/'perf-record.log').open('w') as stderr,(o/'raw-clocks-owner-ticks.csv').open('w',newline='') as cf:
  writer=csv.writer(cf);writer.writerow(['mono_before_ns','realtime_ns','raw_ns','mono_after_ns','owner_pid','owner_utime_ticks','owner_stime_ticks']);perf=subprocess.Popen(av,cwd=r,stdout=stdout,stderr=stderr,start_new_session=True);e['perf_identity']=info(perf.pid);assert e['perf_identity'];e['launch_mono_ns']=time.monotonic_ns();save();print(json.dumps({'stage':e['state'],'perf_pid':perf.pid,'perf_starttoken':e['perf_identity']['starttoken'],'out':str(o)}),flush=True);deadline=time.monotonic()+180;finalize_deadline=None;owner_identity=None;clock_rows=[];next_family=0
  while perf.poll() is None:
   if time.monotonic()>=next_family:
    family(perf.pid);next_family=time.monotonic()+.05
    candidates=[x for x in observed.values() if x['pid']==x['tgid'] and x['exe']==plan['helper_ELF']]
    if candidates:
     assert len(candidates)==1;owner_identity=candidates[0]
     if e.get('owner_identity') is None:e['owner_identity']=owner_identity;save();print(json.dumps({'stage':'ACTUAL_HELPER_OWNER_IDENTIFIED','owner_pid':owner_identity['pid'],'starttoken':owner_identity['starttoken'],'out':str(o)}),flush=True)
   m0=time.monotonic_ns();rt=time.time_ns();raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW);m1=time.monotonic_ns();owner=info(owner_identity['pid']) if owner_identity else None;row=(m0,rt,raw,m1,owner_identity['pid'] if owner_identity else None,owner['utime_ticks'] if owner else None,owner['stime_ticks'] if owner else None);writer.writerow(row);clock_rows.append(row)
   if owner_identity and identity_gone(owner_identity) and finalize_deadline is None:finalize_deadline=time.monotonic()+60;e['native_identity_gone_observed_mono_ns']=time.monotonic_ns();save()
   if time.monotonic()>=(finalize_deadline if finalize_deadline is not None else deadline):e['guard_failure']='perf natural finalize60s or helper original180s';stop_failed(perf);break
   time.sleep(.01)
  e['perf_exit']=perf.wait();e['perf_terminal_mono_ns']=time.monotonic_ns()
 e['observed_family']=list(observed.values());assert owner_identity is not None,'No actual helper ELF/main TID/starttoken observed';e['perf_identity_gone']=identity_gone(e['perf_identity']);e['owner_identity_gone']=identity_gone(owner_identity);e['group_gone']=group_gone(perf.pid);e['all_observed_identity_gone']=all(identity_gone(x) for x in observed.values());assert not e['forced'] and all(e[x] for x in ['perf_identity_gone','owner_identity_gone','group_gone','all_observed_identity_gone'])
 text=(o/'native.log').read_text();process=one(text,'PROCESS');result=one(text,'RESULT');measurement=one(text,'MEASUREMENT');physical=one(text,'PHYSICAL_BARRIER');archive=one(text,'ARCHIVE_CLOSED');actual=one(text,'ACTUAL_STATE');e.update(process=process,result=result,measurement=measurement,physical=physical,archive=archive,actual_state=actual);assert process['pid']==owner_identity['pid']==result['pid'];assert 'BOOTSTRAP_COMPLETE ' in text and 'WARMUP ' in text and result['ran']==1;assert result['closed']==physical['proven']==archive['closed']==1;assert result['fd_before']==result['fd_after'] and result['threads_before']==result['threads_after'];assert not actual['authority_failed'] and not actual['journal_poisoned'];assert all(v==0 for k,v in physical.items() if k.endswith(('_pending','_jobs','_computing','_ops','_bytes','_rpc','_peers')));assert physical['authority_wal_closed']==physical['worker_a_wal_closed']==physical['worker_b_wal_closed']==1;assert archive['controller_stopped']==1 and all(archive[x]==0 for x in ['controller_pending','controller_bytes','store_pending','store_bytes'])
 e['physical_closed']=True;e['native_exit_expected_from_actual_RESULT_and_pinned_main_source']=2 if result['missing'] else 0;e['native_exit_independently_waited']=False;e['exit_contract']='Direct perf parent owns waitpid(helper); wrapper preserves perf rc. Native source returns missing?2:0 only after ran/closed/FD/thread checks; no independent native wait status is fabricated.'
 assert measurement['expected_due']==result['expected_due']==40000 and measurement['actual_signals']==40;rows=list(csv.DictReader((state/'due-signals.csv').open()));assert len(rows)==40;due=[int(x['absolute_due_ns']) for x in rows];assert all(due[i]-due[i-1]==50_000_000 for i in range(1,40));start=due[0]-100_000_000;end=due[-1]+10_000_000+measurement['observer_lateness_ns'];e['derived_window']={'start_ns':start,'end_ns':end,'not_original_phase_S0_S1':True,'definition':plan['window_definition']}
 offsets=[rt-(m0+m1)//2 for m0,rt,raw,m1,p,u,s in clock_rows];steps=[offsets[i]-offsets[i-1] for i in range(1,len(offsets))];e['clock_observation']={'samples':len(clock_rows),'min_offset_step_ns':min(steps) if steps else None,'max_offset_step_ns':max(steps) if steps else None,'max_abs_offset_step_ns':max(map(abs,steps),default=0),'max_sequential_bracket_ns':max(m1-m0 for m0,rt,raw,m1,p,u,s in clock_rows),'not_simultaneous_or_complete_clock_stability_proof':True}
 assert e['perf_exit'] in [0,2],'Unexpected perf rc; preserve without retry/event fallback';e['perf_data_sha_before']=sha(data);e['record_structure']=record_structure(data);assert e['record_structure']['lost_total']==0
 av=['/usr/local/bin/perf','script','--ns','--show-lost-events','-F','+period','-i',str(data)];e['script_command']=av
 with (o/'perf-script.log').open('w') as stdout,(o/'perf-script.stderr').open('w') as stderr:
  reader=subprocess.Popen(av,cwd=r,stdout=stdout,stderr=stderr,start_new_session=True);e['script_identity']=info(reader.pid);save()
  try:e['script_exit']=reader.wait(timeout=60)
  except subprocess.TimeoutExpired:stop_failed(reader);e['script_exit']=124
 e['script_group_gone']=group_gone(reader.pid);e['script_identity_gone']=e['script_identity'] is not None and identity_gone(e['script_identity']);assert e['script_exit']==0 and e['script_identity_gone'] and e['script_group_gone'] and not e['forced'];assert sha(data)==e['perf_data_sha_before'];summary=decode(o/'perf-script.log',owner_identity['pid'],start,end);assert summary['decoded_samples']==e['record_structure']['sample_records'] and not summary['lost_text'];assert summary['owner_derived_measurement']['samples']>0
 (o/'sample-summary.json').write_text(json.dumps(summary,indent=2)+'\n');e['summary_sha']=sha(o/'sample-summary.json');e['owner_window_samples']=summary['owner_derived_measurement']['samples'];e['decoded_samples']=summary['decoded_samples'];e['perf_data_sha_after']=sha(data);stable();e['source_parent_closure_stable']=True;e['fd_after']=len(list(Path('/proc/self/fd').iterdir()));e['threads_after']=len(list(Path('/proc/self/task').iterdir()));assert e['fd_before']==e['fd_after'] and e['threads_before']==e['threads_after']
 if e['perf_exit']==0:e['state']='PERF_RECORD0_FINALIZED_SCRIPT0_OWNER_SAMPLING_DIAGNOSTIC_NOT_SLO'
 else:e['state']='FINALIZED_READABLE_PARTIAL_PERF_EXIT2_NOT_TOOL_PASS';e['partial_reason']='Actual perf rc2 may propagate helper expected2, but that source is not independently proved; valid header/LOST0/script0 permit limited sampling ranks only.'
except Exception as ex:
 e.update(state='TOOL_OR_DIAGNOSTIC_GAP_PRESERVED_NO_RETRY',error=repr(ex));(o/'error.log').write_text(traceback.format_exc())
finally:
 stop_failed(reader);stop_failed(perf);e['observed_family']=list(observed.values())
 try:stable();e['source_parent_closure_stable']=True
 except Exception as ex:e['final_closure_error']=repr(ex)
 if perf:e['final_perf_group_gone']=group_gone(perf.pid)
 save();print(json.dumps({'state':e['state'],'out':str(o),'perf_exit':e.get('perf_exit'),'native_expected_exit':e.get('native_exit_expected_from_actual_RESULT_and_pinned_main_source'),'owner_window_samples':e.get('owner_window_samples'),'decoded_samples':e.get('decoded_samples'),'error':e.get('error'),'forced':e['forced']}),flush=True)
 if e['state']!='PERF_RECORD0_FINALIZED_SCRIPT0_OWNER_SAMPLING_DIAGNOSTIC_NOT_SLO':raise SystemExit(1)
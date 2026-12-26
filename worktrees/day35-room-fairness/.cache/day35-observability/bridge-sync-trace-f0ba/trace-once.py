from pathlib import Path
import argparse,csv,datetime,decimal,hashlib,json,math,os,re,signal,subprocess,time,traceback
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=Path(__file__).resolve().parent;plan=json.loads((c/'plan.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
ap=argparse.ArgumentParser();ap.add_argument('--run',action='store_true');args=ap.parse_args()
if not args.run:
 print(json.dumps({'state':'CACHE_PREPARED_NOT_RUN','command':['python3',str(Path(__file__).resolve()),'--run'],'plan_sha':sha(c/'plan.json')}));raise SystemExit(0)
o=c/('trace-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));o.mkdir();e={'state':'PREFLIGHT','out':str(o),'forced':False,'formal_slo':False,'runner_sha':sha(__file__),'plan_sha':sha(c/'plan.json'),'scope':plan['scope']};save=lambda:(o/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
proc=None;observed={}
def verify(values):
 for p,v in values.items():assert Path(p).is_file() and sha(p)==v,p

def group_gone(pgid):
 try:os.killpg(pgid,0);return False
 except ProcessLookupError:return True

def proc_info(pid):
 try:
  p=Path('/proc',str(pid));text=(p/'stat').read_text();words=text[text.rindex(')')+2:].split();status=(p/'status').read_text();tgid=int(re.search(r'^Tgid:\s+(\d+)',status,re.M).group(1))
  return {'pid':pid,'tgid':tgid,'ppid':int(words[1]),'pgid':int(words[2]),'starttoken':int(words[19]),'exe':str((p/'exe').resolve()),'comm':(p/'comm').read_text().strip()}
 except (OSError,ValueError,AttributeError):return None

def observe_family(rootpid):
 queue=[rootpid];visited=set()
 while queue:
  pid=queue.pop()
  if pid in visited:continue
  visited.add(pid);info=proc_info(pid)
  if not info:continue
  observed.setdefault(str(pid)+':'+str(info['starttoken']),info)
  try:tasks=list(Path('/proc',str(pid),'task').iterdir())
  except OSError:continue
  for task in tasks:
   tid=int(task.name);ti=proc_info(tid)
   if ti:observed.setdefault(str(tid)+':'+str(ti['starttoken']),ti)
   try:queue.extend(int(x) for x in (task/'children').read_text().split())
   except OSError:pass

def process_identity_gone(info):
 now=proc_info(info['pid']);return now is None or now['starttoken']!=info['starttoken']

def stable():
 verify(plan['immutable_files']);assert sha(__file__)==e['runner_sha'];assert sha(c/'plan.json')==e['plan_sha'];assert not os.environ.get('LD_PRELOAD'),'No replacement clocks/libraries'
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=r,text=True).strip()==plan['source_commit'];assert not subprocess.check_output(['git','status','--porcelain'],cwd=r,text=True).strip()
 verify({str(r/p):v for p,v in parent['source_hashes'].items()});verify(parent['artifacts']);verify(actual_archives)
 for group in ['dependencies','DSOs','artifacts']:verify(built[group])
 verify({str(r/p):v for p,v in bridgeplan['actual_source_sha256'].items()})

def fields(log,prefix):
 rows=[x for x in log.splitlines() if x.startswith(prefix)];assert len(rows)==1,(prefix,len(rows));return {k:int(v) if v.isdigit() else v for k,v in [x.split('=',1) for x in rows[0].split()[1:] if '=' in x]}

def target_class(path,state):
 clean=path.removesuffix(' (deleted)');p=Path(clean);base=state/'state';isdir=p.is_dir();directory='directory' if isdir else 'file'
 if clean==str(base/'lobby'/'archives') or clean.startswith(str(base/'lobby'/'archives')+'/'):area='archive_store'
 elif clean==str(base/'lobby') or clean.startswith(str(base/'lobby')+'/'):area='lobby'
 elif clean==str(base/'room-a') or clean.startswith(str(base/'room-a')+'/'):area='worker_a'
 elif clean==str(base/'room-b') or clean.startswith(str(base/'room-b')+'/'):area='worker_b'
 else:area='other'
 return area,directory

def distribution(values):
 xs=sorted(values);n=len(xs)
 if not n:return {'count':0,'min_ns':None,'median_ns':None,'p99_ns':None,'max_ns':None}
 return {'count':n,'min_ns':xs[0],'median_ns':xs[n//2] if n%2 else (xs[n//2-1]+xs[n//2])/2,'p99_ns':xs[(99*n+99)//100-1],'max_ns':xs[-1]}

def parse_traces(state):
 rows=[];bad=[];files=[];pending={};signals=[]
 for p in sorted(o.glob('sync.trace.*')):
  assert p.name.rsplit('.',1)[1].isdigit(),p;tid=int(p.name.rsplit('.',1)[1]);natural=False
  for number,line in enumerate(p.read_text().splitlines(),1):
   if line.startswith('+++ exited with '):natural=line=='+++ exited with 0 +++';continue
   if line.startswith('--- '):signals.append({'tid':tid,'line':line});continue
   if '<unfinished ...>' in line:assert tid not in pending;pending[tid]=line.split('<unfinished ...>',1)[0];continue
   if line.startswith('<... '):
    match=re.match(r'<\.\.\. (fdatasync|fsync) resumed>(.*)',line)
    if not match or tid not in pending:bad.append({'tid':tid,'line':number,'text':line});continue
    line=pending.pop(tid)+match.group(2)
   match=re.fullmatch(r'(fdatasync|fsync)\((.*)\)\s+=\s+(-?\d+)(.*?)\s+<([0-9.]+)>',line)
   if not match:bad.append({'tid':tid,'line':number,'text':line});continue
   arg=re.fullmatch(r'(\d+)<(.+)>',match.group(2).strip())
   if not arg:bad.append({'tid':tid,'line':number,'text':line});continue
   area,kind=target_class(arg.group(2),state);duration_ns=int(decimal.Decimal(match.group(5))*1_000_000_000)
   rows.append({'tid':tid,'syscall':match.group(1),'fd':int(arg.group(1)),'path':arg.group(2),'area':area,'target_kind':kind,'return':int(match.group(3)),'return_detail':match.group(4).strip(),'duration_text_seconds':match.group(5),'duration_ns':duration_ns,'trace_file':p.name,'line':number})
  files.append({'file':str(p),'sha':sha(p),'tid':tid,'natural_exit0':natural,'observed_identities':[x for x in observed.values() if x['pid']==tid]})
 assert files and rows and not pending and not bad,{'files':len(files),'rows':len(rows),'pending':pending,'bad':bad}
 assert all(x['natural_exit0'] for x in files),files
 with (o/'sync-calls.csv').open('w',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
 grouped={};by_path={};by_tid={}
 for row in rows:
  key='/'.join([row['area'],row['target_kind'],row['syscall']]);grouped.setdefault(key,[]).append(row['duration_ns']);by_path.setdefault(row['path']+'/'+row['syscall'],[]).append(row['duration_ns']);by_tid.setdefault(str(row['tid'])+'/'+key,[]).append(row['duration_ns'])
 for area in ['lobby','worker_a','worker_b','archive_store']:
  for kind in ['file','directory']:
   for syscall in ['fdatasync','fsync']:grouped.setdefault('/'.join([area,kind,syscall]),[])
 summary={'scope':'ENTIRE_TRACED_BRIDGE_LIFETIME_INCLUDING_BOOTSTRAP_WARMUP_COHORT_AND_CLOSE_NOT_COHORT_ONLY','duration_unit':'strace5.16 -T prints elapsed syscall seconds, default microsecond print precision; converted exactly to integer ns, not nanosecond accuracy','rank':'p99 nearest-rank ceil(.99*N), median middle or mean of two middles','per_target_syscall':{k:distribution(v) for k,v in grouped.items()},'per_path':{k:distribution(v) for k,v in by_path.items()},'per_tid_target':{k:distribution(v) for k,v in by_tid.items()},'total_calls':len(rows),'syscall_error_count':sum(x['return']!=0 for x in rows),'unknown_target_calls':sum(x['area']=='other' for x in rows),'trace_files':files,'unparsed':bad,'signals':signals,'cohort_wall_time_interpolation':False,'caller_limitation':'Decoded target path does not identify which caller fsync-ed a shared parent directory. No wall timestamp or cross-TID total ordering is invented.'}
 (o/'sync-analysis.json').write_text(json.dumps(summary,indent=2)+'\n');return summary
try:
 verify(plan['immutable_files']);parent=json.loads(Path(plan['parent_evidence']).read_text());built=json.loads(Path(plan['build_evidence']).read_text());untraced=json.loads(Path(plan['untraced_evidence']).read_text());bridgeplan=json.loads(Path(plan['bridge_plan']).read_text())
 actual_archives=bridgeplan['current_f0ba_new_archives'];assert len(actual_archives)==7 and all(Path(p).is_absolute() for p in actual_archives);assert actual_archives==built['current_f0ba_map_proof']['seven_correct_ABI_archive_extractions'];assert len({Path(p).name for p in actual_archives})==7 and {Path(p).name:v for p,v in actual_archives.items()}==parent['new_archive_hashes'];e['actual_archive_paths']=actual_archives
 assert parent['source_commit']==plan['source_commit'] and 'terminal' in parent['stage'].lower() and not parent['forced'] and parent['pid_gone'] and parent['physical_closed'];assert len(parent['artifacts'])==1217 and len(parent['new_archive_hashes'])==7 and len(parent['source_hashes'])==326
 assert built['state']=='BUILT_NOT_RUN' and built['source_commit']==plan['source_commit'] and len(built['artifacts'])==4 and len(built['dependencies'])==1082 and len(built['DSOs'])==10;assert built['ELF']==plan['ELF']
 assert untraced['state']=='REAL_BRIDGE_PASS_NOT_FORMAL_SLO' and untraced['native_exit']==0 and untraced['physical_closed'] and untraced['source_and_artifacts_stable'];assert built['parent_evidence_sha']==untraced['parent_evidence_sha']==sha(plan['parent_evidence']);stable()
 e['inheritance']={'parent_artifacts':1217,'parent_sources':326,'correct_ABI_archives':7,'bridge_artifacts':4,'actual_bridge_dependencies':1082,'DSOs':10};e['before']={**parent['artifacts'],**actual_archives,**built['artifacts'],**built['dependencies'],**built['DSOs']};verify(e['before']);e['strace_version_metadata']=plan['strace_version_metadata'];state=o/'state';state.mkdir();prefix=o/'sync.trace';av=['/usr/bin/strace','-ff','-yy','-T','-e','trace=fdatasync,fsync','-o',str(prefix),'--',built['ELF'],str(state)]
 with (c/'one-shot.claim').open('x') as claim:claim.write(str(o)+'\n')
 e['command']=av;e['fd_before']=len(list(Path('/proc/self/fd').iterdir()));e['threads_before']=len(list(Path('/proc/self/task').iterdir()));e['state']='TRACED_BRIDGE_RUNNING';save()
 with (o/'bridge.log').open('w') as stdout,(o/'strace.stderr').open('w') as stderr,(o/'raw-clocks.csv').open('w',newline='') as cf:
  cw=csv.writer(cf);cw.writerow(['mono_before_ns','real_ns','raw_ns','mono_after_ns']);proc=subprocess.Popen(av,cwd=r,stdout=stdout,stderr=stderr,start_new_session=True);e['tracer']=proc_info(proc.pid);assert e['tracer'];e['tracer']['pgid']=os.getpgid(proc.pid);e['launch_mono_ns']=time.monotonic_ns();save();print(json.dumps({'stage':e['state'],'tracer_pid':proc.pid,'starttoken':e['tracer']['starttoken'],'pgid':e['tracer']['pgid'],'out':str(o)}),flush=True);deadline=time.monotonic()+240;next_family=0;clock_rows=[]
  while proc.poll() is None:
   m0=time.monotonic_ns();rt=time.time_ns();raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW);m1=time.monotonic_ns();row=(m0,rt,raw,m1);cw.writerow(row);clock_rows.append(row)
   if time.monotonic()>=next_family:observe_family(proc.pid);next_family=time.monotonic()+.05
   if time.monotonic()>=deadline:
    e['forced']=True;os.killpg(proc.pid,signal.SIGTERM)
    try:proc.wait(timeout=5)
    except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
    break
   time.sleep(.01)
  e['tracer_exit']=proc.wait();e['terminal_mono_ns']=time.monotonic_ns()
 e['observed_family']=list(observed.values());e['observed_process_identity_gone']=all(process_identity_gone(x) for x in observed.values());e['tracer_identity_gone']=process_identity_gone(e['tracer']);e['process_group_gone']=group_gone(e['tracer']['pgid']);assert e['tracer_exit']==0 and not e['forced'] and e['tracer_identity_gone'] and e['observed_process_identity_gone'] and e['process_group_gone'];assert any(x['exe']==built['ELF'] for x in observed.values()),'Actual helper PID/starttoken was not observed'
 log=(o/'bridge.log').read_text();result=fields(log,'BRIDGE_RESULT ');capture=fields(log,'COHORT_CAPTURE ');instance=fields(log,'AUTOMATIC_INSTANCE ');physical=fields(log,'PHYSICAL_BARRIER ');e.update(result=result,cohort_capture=capture,automatic_instance=instance,physical_barrier=physical)
 assert result['accepted']==1 and result['expected']==result['seen']==result['sample_count']==40 and not any(result[x] for x in ['missing','collector_errors','observer_failures','authority_failed']);assert result['callback_total']==result['auto_applied'];assert capture['end_reached']==1 and result['physical_closed']==1;assert result['fd_before']==result['fd_after'] and result['threads_before']==result['threads_after'];assert instance['bound']==instance['worker_uuid_preserved']==1;assert instance['T0_ns']-instance['warm_start_ns']==10_000_000_000 and instance['T1_ns']-instance['T0_ns']==1_000_000_000;assert log.count('OWNERS_BARRIER proven=1')==2 and log.count('PHYSICAL_BARRIER proven=1')==1;assert physical['proven']==physical['authority_wal_closed']==physical['worker_a_wal_closed']==physical['worker_b_wal_closed']==1;assert all(v==0 for k,v in physical.items() if k.endswith(('_jobs','_ops','_bytes','_rpc','_peers')))
 owner_rows=[fields(line,'OWNERS_BARRIER ') for line in log.splitlines() if line.startswith('OWNERS_BARRIER ')];assert len(owner_rows)==2
 for row in owner_rows:assert row['proven']==row['authority_wal_closed']==row['archive_closed']==1 and row['controller_pending']==row['store_pending']==0
 e['owners_barriers']=owner_rows
 analysis=parse_traces(state);e['sync_calls']=analysis['total_calls'];offsets=[rt-(m0+m1)//2 for m0,rt,raw,m1 in clock_rows];steps=[offsets[i]-offsets[i-1] for i in range(1,len(offsets))];e['raw_clock_observation']={'samples':len(clock_rows),'max_sample_bracket_ns':max(m1-m0 for m0,rt,raw,m1 in clock_rows),'min_offset_step_ns':min(steps) if steps else None,'max_offset_step_ns':max(steps) if steps else None,'max_abs_offset_step_ns':max(map(abs,steps),default=0),'interpretation':'Sequential10ms observer samples, not simultaneous/absolute clock accuracy or proof of no missed jump. No strace wall timestamp interpolation/cohort attribution.'}
 stable();verify(e['before']);e['source_artifacts_dependencies_DSOs_stable']=True;e['fd_after']=len(list(Path('/proc/self/fd').iterdir()));e['threads_after']=len(list(Path('/proc/self/task').iterdir()));assert e['fd_before']==e['fd_after'] and e['threads_before']==e['threads_after'];e['native_seconds']=(e['terminal_mono_ns']-e['launch_mono_ns'])/1e9;e['traced_bridge_p99_upper_ns']=result['p99_upper_ns'];e['untraced_reference_p99_upper_ns']=untraced['result']['p99_upper_ns'];e['timing_claim']='Ptrace-perturbed full-lifetime syscall duration distribution and separate traced bridge histogram; no exact speedup or formal/untraced P99 claim.';e['state']='SINGLE_TRACED_BRIDGE_CLOSED_SYNC_DURATIONS_DECODED_NOT_FORMAL_SLO'
except Exception as ex:
 e.update(state='TOOL_OR_BRIDGE_OR_PARSE_GAP_PRESERVED_NO_RETRY',error=repr(ex));(o/'error.log').write_text(traceback.format_exc())
finally:
 if proc is not None and proc.poll() is None:
  e['forced']=True;os.killpg(proc.pid,signal.SIGTERM)
  try:proc.wait(timeout=5)
  except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
 e['observed_family']=list(observed.values());save();print(json.dumps({'state':e['state'],'out':str(o),'error':e.get('error'),'tracer_exit':e.get('tracer_exit'),'sync_calls':e.get('sync_calls'),'formal_slo':False}),flush=True)
 if e['state']!='SINGLE_TRACED_BRIDGE_CLOSED_SYNC_DURATIONS_DECODED_NOT_FORMAL_SLO':raise SystemExit(1)
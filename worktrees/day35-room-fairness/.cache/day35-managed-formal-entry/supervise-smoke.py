from pathlib import Path
import subprocess,os,time,json,hashlib,signal,csv,datetime,traceback
R=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');C=Path(__file__).resolve().parent;B=C/'build-smoke-20261105-233820';O=C/('supervised-smoke-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));O.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
plan=json.loads((C/'preparation.json').read_text());built=json.loads((B/'evidence.json').read_text());audit=json.loads((B/'build-audit.json').read_text());elf=Path(built['ELF']);tracked={**built['dependencies'],**built['artifacts'],**audit['map_LOAD_SHA']}
for token in subprocess.check_output(['ldd',str(elf)],text=True).split():
 if token.startswith('/') and Path(token).is_file():tracked[str(Path(token).resolve())]=sha(Path(token).resolve())
for f in ['managed-formal-entry.cpp','managed-entry.py','preparation.json','supervise-smoke.py']:tracked[str(C/f)]=sha(C/f)
E={'status':'PREFLIGHT','source_commit':plan['target_head'],'formal':False,'forced':False,'out':str(O),'build':str(B),'guard_seconds':300,'commands':[]};P=None;seen={}
def save(): (O/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def stable():
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=R,text=True).strip()==plan['target_head']
 assert not subprocess.check_output(['git','status','--porcelain'],cwd=R,text=True).strip()
 for f,v in tracked.items():assert sha(f)==v,f
 assert sha(C/'managed-formal-entry.cpp')==plan['candidate_sha256'] and sha(C/'managed-entry.py')==plan['driver_sha256']
 assert not os.environ.get('LD_PRELOAD') and not os.environ.get('LD_AUDIT')
def info(pid):
 try:
  d=Path('/proc',str(pid));a=(d/'stat').read_text();s=a[a.rindex(')')+2:].split();return {'pid':pid,'pgid':int(s[2]),'starttoken':int(s[19]),'exe':str((d/'exe').resolve())}
 except (OSError,ValueError):return None
def gone(x):a=info(x['pid']);return a is None or a['starttoken']!=x['starttoken']
def groupgone(pid):
 try:os.killpg(pid,0);return False
 except ProcessLookupError:return True
def observe(pid):
 todo=[pid];visited=set()
 while todo:
  n=todo.pop()
  if n in visited:continue
  visited.add(n);x=info(n)
  if not x:continue
  seen[(n,x['starttoken'])]=x
  try:tasks=list(Path('/proc',str(n),'task').iterdir())
  except OSError:continue
  for t in tasks:
   z=info(int(t.name))
   if z:seen[(z['pid'],z['starttoken'])]=z
   try:todo.extend(int(v) for v in (t/'children').read_text().split())
   except OSError:pass
try:
 stable();assert built['status']=='BUILT_NOT_RUN' and built['profile']=='smoke';assert sha(elf)=='fba996963ba800a02df9d8ec29accb054cb0bfaf9b690db0622f59b951737b1e'
 E['tracked_hashes']=tracked;E['status']='RUNNING';E['fd_before']=len(list(Path('/proc/self/fd').iterdir()));E['threads_before']=len(list(Path('/proc/self/task').iterdir()));save()
 argv=['python3',str(C/'managed-entry.py'),'run','--profile','smoke','--build-dir',str(B)]
 with (O/'driver.log').open('w') as log,(O/'clocks.csv').open('w',newline='') as clocks:
  w=csv.writer(clocks);w.writerow(['mono_before_ns','realtime_ns','raw_ns','mono_after_ns']);P=subprocess.Popen(argv,cwd=R,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);E['driver_identity']=info(P.pid);E['argv']=argv;save();print(json.dumps({'status':'RUNNING','pid':P.pid,'out':str(O)}),flush=True);end=time.monotonic()+300;nextscan=0
  while P.poll() is None:
   m0=time.monotonic_ns();rt=time.time_ns();raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW);m1=time.monotonic_ns();w.writerow([m0,rt,raw,m1])
   if time.monotonic()>=nextscan:observe(P.pid);nextscan=time.monotonic()+.1
   if time.monotonic()>=end:E['forced']=True;os.killpg(P.pid,signal.SIGTERM);break
   time.sleep(.01)
  try:E['driver_exit']=P.wait(timeout=5)
  except subprocess.TimeoutExpired:E['forced']=True;os.killpg(P.pid,signal.SIGKILL);E['driver_exit']=P.wait()
 E['observed_identities']=list(seen.values());native=[x for x in seen.values() if x['exe']==str(elf)];assert len(native)==1,native;E['native_identity']=native[0];E['all_observed_gone']=all(gone(x) for x in seen.values());E['group_gone']=groupgone(P.pid);assert E['all_observed_gone'] and E['group_gone'] and not E['forced']
 rows=[json.loads(line) for line in (O/'driver.log').read_text().splitlines() if line.startswith('{')];result=rows[-1];E['run_evidence']=str(Path(result['out'])/'evidence.json');actual=json.loads(Path(E['run_evidence']).read_text());assert len(actual['commands'])==1 and actual['commands'][0]['pid']==native[0]['pid'];E['native_exit']=actual['commands'][0]['rc'];E['run_status']=actual['status'];stable();E['stable']=True;E['fd_after']=len(list(Path('/proc/self/fd').iterdir()));E['threads_after']=len(list(Path('/proc/self/task').iterdir()));assert E['fd_before']==E['fd_after'] and E['threads_before']==E['threads_after'];E['status']='SMOKE_PASS_NOT_FORMAL' if E['driver_exit']==E['native_exit']==0 and actual['status']=='SMOKE_PASS_NOT_FORMAL' else 'SMOKE_FAILURE_PRESERVED'
except Exception as ex:E.update(status='SUPERVISOR_OR_NATIVE_GAP_PRESERVED',error=repr(ex));(O/'error.log').write_text(traceback.format_exc())
finally:
 if P and (P.poll() is None or not groupgone(P.pid)):
  E['forced']=True
  try:os.killpg(P.pid,signal.SIGTERM)
  except ProcessLookupError:pass
  try:P.wait(timeout=5)
  except subprocess.TimeoutExpired:os.killpg(P.pid,signal.SIGKILL);P.wait()
 save();print(json.dumps({'status':E['status'],'out':str(O),'driver_exit':E.get('driver_exit'),'native_exit':E.get('native_exit'),'error':E.get('error')}),flush=True)
raise SystemExit(0 if E['status']=='SMOKE_PASS_NOT_FORMAL' else 1)

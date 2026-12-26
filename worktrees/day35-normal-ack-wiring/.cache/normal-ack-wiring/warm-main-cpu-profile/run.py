import hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback,xml.etree.ElementTree as ET
from pathlib import Path
S=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-normal-ack-wiring')
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
Binding=S/'.cache/normal-ack-wiring/normal-binding.json'
FILES=json.loads(Binding.read_text())['source_pins']
R=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-normal-ack-wiring/.cache/normal-ack-wiring/warm-main-cpu-profile')
assert R.is_dir(); E={'scope':'focused existing Debug UBSan; actual Service opt-in ACK integration with genuine1001 Playing recovered fixture; no six-process/public workload, not full fresh-header closure or Day35 acceptance','source_pins':FILES,'commands':[],'status':'running','pg':False,'fault_injection':False,'full_day35':False}
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(): (R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def birth(pid):
 try:return Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()[19]
 except FileNotFoundError:return None
def snapshot():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
def checkpins(root):
 for f,h in FILES.items():assert sha(root/f)==h,(root,f)
def groupgone(pgid):
 try:os.killpg(pgid,0);return False
 except ProcessLookupError:return True
def cleanup(p,row):
 row['cleanup_required']=True
 if not groupgone(p.pid):
  os.killpg(p.pid,signal.SIGTERM)
  until=time.monotonic()+5
  while time.monotonic()<until:
   p.poll()
   if groupgone(p.pid):break
   time.sleep(.02)
  if not groupgone(p.pid):
   os.killpg(p.pid,signal.SIGKILL)
 if p.poll() is None:p.wait(timeout=5)
 row['cleanup_group_gone']=groupgone(p.pid);save()
def run(name,argv,cwd,timeout):
 log=R/(name+'.log');row={'name':name,'argv':list(map(str,argv)),'cwd':str(cwd)};E['commands'].append(row);save()
 with log.open('wb') as out:
  p=subprocess.Popen(list(map(str,argv)),cwd=cwd,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=dict(os.environ,UBSAN_OPTIONS="halt_on_error=1:print_stacktrace=1"))
  row.update(pid=p.pid,birth=birth(p.pid),pgid=p.pid);save()
  try:row['rc']=p.wait(timeout=timeout)
  except BaseException:
   cleanup(p,row);raise
 row['reaped']=p.poll() is not None;row['pid_birth_remaining']=birth(p.pid)
 row['group_gone']=groupgone(p.pid)
 if not row['group_gone']:cleanup(p,row)
 row['log_sha256']=sha(log);save();assert 'runtime error:' not in log.read_text(errors='replace');assert row['rc']==0 or (name=='record' and row['rc']==1),(name,row['rc'],str(log));assert row['group_gone']
 return log
P=json.loads((R/'plan.json').read_text());E['scope']=P['scope'];E['resources_before']=snapshot();save()
try:
 checkpins(S);checkpins(M)
 run('compile',P['compile'],P['compile_cwd'],180)
 run('link',P['link'],P['link_cwd'],120)
 E['binary_sha256']=sha(R/'profile-tests');save()
 run('record',P['record'],R,120)
 assert (R/'perf.data').stat().st_size>0
 run('script',P['script'],R,120)
 run('report',P['report'],R,120)
 E['perf_data_sha256']=sha(R/'perf.data');E['perf_data_bytes']=(R/'perf.data').stat().st_size;E['status']='profile_terminal_unscored'
except BaseException as exc:
 E.update(status='diagnostic_failure',error=repr(exc),traceback=traceback.format_exc())
finally:
 E['resources_after']=snapshot();checkpins(S);checkpins(M);save();print(json.dumps({'evidence':str(R/'evidence.json'),'state':E['status'],'commands':[(x['name'],x.get('rc')) for x in E['commands']]}),flush=True)

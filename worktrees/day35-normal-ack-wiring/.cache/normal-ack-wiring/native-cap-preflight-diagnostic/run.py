import hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback,xml.etree.ElementTree as ET
from pathlib import Path
S=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-normal-ack-wiring')
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
Binding=S/'.cache/normal-ack-wiring/normal-binding.json'
FILES=json.loads(Binding.read_text())['source_pins']
R=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-normal-ack-wiring/.cache/normal-ack-wiring/native-cap-preflight-diagnostic')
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
 row['log_sha256']=sha(log);save();assert 'runtime error:' not in log.read_text(errors='replace');assert row['rc']==0,(name,row['rc'],str(log));assert row['group_gone']
 return log
P=json.loads((R/'execution-plan.json').read_text());E['scope']=P['scope'];E['resources_before']=snapshot();save()
def bindings():
 checkpins(S);checkpins(M)
 for f,h in (P['source_pins']|P['library_pins']).items():assert sha(f)==h
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=M,text=True).strip()==P['current_m_head']
try:
 bindings()
 for name,argv,cwd in P['compile']:run('compile-'+name,argv,cwd,240)
 run('link',P['link'],P['link_cwd'],120)
 maptext=(R/'link.map').read_text();assert 'libarena_lobby_room_coordinator.a(RoomCoordinator.cpp.o)' not in maptext and str(R/'coordinator.o') in maptext
 E['original_Co_archive_member_extracted']=False;E['binary_sha256']=sha(R/'counter-tests');save()
 run('run',P['run'],R,120)
 E['status']='diagnostic_pass_unscored'
except BaseException as exc:
 E.update(status='diagnostic_terminal',error=repr(exc),traceback=traceback.format_exc())
finally:
 E['resources_after']=snapshot();bindings();save();print(json.dumps({'evidence':str(R/'evidence.json'),'state':E['status'],'commands':[(x['name'],x.get('rc')) for x in E['commands']]}),flush=True)

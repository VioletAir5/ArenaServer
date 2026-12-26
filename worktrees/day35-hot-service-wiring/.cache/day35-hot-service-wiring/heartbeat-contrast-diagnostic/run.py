import hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback,xml.etree.ElementTree as ET
from pathlib import Path
S=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-hot-service-wiring')
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
Binding=S/'.cache/day35-hot-service-wiring/normal-binding.json'
FILES=json.loads(Binding.read_text())['source_pins']
R=S/'.cache/day35-hot-service-wiring/heartbeat-contrast-diagnostic'
E={'scope':'focused existing Debug UBSan; actual Service opt-in ACK integration with genuine1001 Playing recovered fixture; no six-process/public workload, not full fresh-header closure or Day35 acceptance','source_pins':FILES,'commands':[],'status':'running','pg':False,'fault_injection':False,'full_day35':False}
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(): (R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def birth(pid):
 try:return Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()[19]
 except FileNotFoundError:return None
def snapshot():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
def checkpins(root):
 for f,h in FILES.items():assert sha(root/f)==h,(root,f)
 if root==M:
  for f,h in json.loads(Binding.read_text()).get('extra_m_pins',{}).items():assert sha(root/f)==h,(root,f)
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
 row['log_sha256']=sha(log);save();assert 'runtime error:' not in log.read_text(errors='replace');assert row['rc'] in ([0,1] if name=='diag' else [0]),(name,row['rc'],str(log));assert row['group_gone']
 return log



E['scope']='Unscored cachedTest contrast: genuine same-transport250msServiceheartbeats with fresh1scontrolbudget; unchanged1001/1sInput/1slease/8swait andproduction; no SLOacceptance';E['resources_before']=snapshot();save()
try:
 checkpins(S);checkpins(M)
 command=next(x for x in json.loads((B/'compile_commands.json').read_text()) if x['file'].endswith('/tests/lobby/HotOfferServiceTest.cpp'))
 argv=shlex.split(command['command']);argv[argv.index('-o')+1]=str(R/'diag.o');argv[argv.index('-c')+1]=str(R/'HotOfferServiceDiagnostic.cpp');argv+=['-iquote',str(M/'tests/lobby'),'-MD','-MF',str(R/'diag.d')]
 run('compile',argv,command['directory'],180)
 link=shlex.split((B/'tests/lobby/CMakeFiles/arena_hot_offer_service_tests.dir/link.txt').read_text());link=[str(R/'diag.o') if x.endswith('HotOfferServiceTest.cpp.o') else x for x in link];link[link.index('-o')+1]=str(R/'diag-tests');link+=['-Wl,-Map,'+str(R/'link.map')]
 run('link',link,B/'tests/lobby',120);E['binary_sha256']=sha(R/'diag-tests');save()
 log=run('diag',[R/'diag-tests','--gtest_filter=HotOfferService.RealWalSelectorsSurvivePublicTimeoutAndExportOneDrainedAlias','--gtest_output=xml:'+str(R/'diag.xml')],M,240)
 E['diagnostic_lines']=[line for line in log.read_text().splitlines() if line.startswith('ROOT_')];checkpins(S);checkpins(M);E['resources_after']=snapshot();assert E['resources_before']==E['resources_after'];E['status']='diagnostic-complete-not-acceptance';save();print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'lines':E['diagnostic_lines']}),flush=True)
except BaseException as exc:
 E.update(status='failed',error=repr(exc),traceback=traceback.format_exc(),resources_after=snapshot());save();print(json.dumps({'evidence':str(R/'evidence.json'),'error':repr(exc)}),flush=True);raise

import hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback,xml.etree.ElementTree as ET
from pathlib import Path
S=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-normal-ack-operations')
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
Binding=S/'.cache/day35-normal-ack-operations/normal-binding.json'
FILES=json.loads(Binding.read_text())['source_pins']
R=S/'.cache/day35-normal-ack-operations'/('normal-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()))
R.mkdir(); E={'scope':'focused existing Debug UBSan; actual loopback Client/Server and trace tests; no six-process/public workload, not full fresh-header closure or Day35 acceptance','source_pins':FILES,'commands':[],'status':'running','pg':False,'fault_injection':False,'full_day35':False}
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
E['scope']='Focused existing Debug UBSan codec/writer23 tests with fixed synthetic reports and actual private file syscalls/failure wraps; frozen M Service headers only; no Service/PG/public/heap/SLO acceptance';E['resources_before']=snapshot();save()
try:
 binding=json.loads(Binding.read_text());E['binding_sha256']=sha(Binding);checkpins(S)
 for f,h in binding['overlay_pins'].items():assert sha(M/f)==h
 command=next(x for x in json.loads((B/'compile_commands.json').read_text()) if x['file'].endswith('/tests/lobby/LobbyServiceTest.cpp'))
 for name,source in [('operations',S/'services/lobby/app/NormalAckOperations.cpp'),('tests',S/'tests/lobby/NormalAckOperationsTest.cpp')]:
  argv=shlex.split(command['command']);argv[argv.index('-o')+1]=str(R/(name+'.o'));argv[argv.index('-c')+1]=str(source);argv+=['-MD','-MF',str(R/(name+'.d'))]
  run('compile-'+name,argv,command['directory'],180)
 binary=R/'operations-tests';link=['/usr/bin/g++-15','-g','-fsanitize=undefined','-no-pie',str(R/'operations.o'),str(R/'tests.o'),str(B/'lib/libgtest_main.a'),str(B/'lib/libgtest.a'),'-Wl,--wrap=write','-Wl,--wrap=fsync','-Wl,--wrap=close','-Wl,--wrap=renameat2','-Wl,-Map,'+str(R/'link.map'),'-o',str(binary)]
 run('link',link,R,120);E['binary_sha256']=sha(binary);save()
 xmlpath=R/'tests.xml';run('tests',[binary,'--gtest_output=xml:'+str(xmlpath)],R,120)
 xml=ET.parse(xmlpath).getroot();cases=xml.findall('.//testcase');expected=set(re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)',(S/'tests/lobby/NormalAckOperationsTest.cpp').read_text()))
 assert {(x.get('classname'),x.get('name')) for x in cases}==expected and len(cases)==23 and not xml.findall('.//failure') and not xml.findall('.//skipped') and int(xml.get('disabled','0'))==0
 E['tests_passed']=len(cases);E['case_names']=[x.get('name') for x in cases];checkpins(S)
 for f,h in binding['overlay_pins'].items():assert sha(M/f)==h
 E['binary_after_sha256']=sha(binary);assert E['binary_after_sha256']==E['binary_sha256'];E['resources_after']=snapshot();assert E['resources_after']==E['resources_before'];E['status']='passed';save();print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'cases':len(cases)}),flush=True)
except BaseException as exc:
 E.update(status='failed',error=repr(exc),traceback=traceback.format_exc(),resources_after=snapshot());save();print(json.dumps({'evidence':str(R/'evidence.json'),'error':repr(exc)}),flush=True);raise

import hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback,xml.etree.ElementTree as ET
from pathlib import Path
S=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-hot-offer-audit')
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
Binding=S/'.cache/day35-hot-offer-audit/cmake-binding.json'
FILES=json.loads(Binding.read_text())['source_pins']
R=S/'.cache/day35-hot-offer-audit'/('normal-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()))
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
E['scope']='Registered normal CMake/CTest Hot27 plus one Python fixture-unit entry running22 mock tests; no actual AH/PG/network/load/SLO. Existing Debug UBSan incremental closure.';E['resources_before']=snapshot();save()
try:
 binding=json.loads(Binding.read_text());E['binding_sha256']=sha(Binding);checkpins(S);checkpins(M)
 run('configure',['/usr/local/bin/cmake','-S',M,'-B',B],M,180)
 run('build',['/usr/local/bin/cmake','--build',B,'--target','arena_hot_offer_audit_tests','--parallel','2','--verbose'],M,600)
 binary=B/'tests/lobby/arena_hot_offer_audit_tests';E['binary_sha256']=sha(binary);save()
 priorxml=ET.parse(S/'.cache/day35-hot-offer-audit/normal-20261117-181930-337471/tests.xml').getroot();wanted={x.get('classname')+'.'+x.get('name') for x in priorxml.findall('.//testcase')}|{'PublicProcessFixtureUnit'};assert len(wanted)==28
 regex='^('+'|'.join(re.escape(x) for x in sorted(wanted))+')$';xmlpath=R/'ctest.xml'
 run('ctest',['/usr/local/bin/ctest','--test-dir',B,'--output-on-failure','--parallel','1','-R',regex,'--output-junit',str(xmlpath)],M,120)
 xml=ET.parse(xmlpath).getroot();cases=xml.findall('.//testcase');assert len(cases)==28 and {x.get('name') for x in cases}==wanted and not xml.findall('.//failure') and not xml.findall('.//skipped')
 fixture=next(x for x in cases if x.get('name')=='PublicProcessFixtureUnit');assert 'Ran 22 tests' in ''.join(fixture.itertext())
 E['ctest_entries_passed']=28;E['unique_cpp_cases']=27;E['pure_fixture_cases']=22;E['binary_after_sha256']=sha(binary);assert E['binary_sha256']==E['binary_after_sha256'];checkpins(S);checkpins(M);E['resources_after']=snapshot();assert E['resources_after']==E['resources_before'];E['status']='passed';save();print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'CTest_entries':28,'cpp':27,'fixture':22}),flush=True)
except BaseException as exc:
 E.update(status='failed',error=repr(exc),traceback=traceback.format_exc(),resources_after=snapshot());save();print(json.dumps({'evidence':str(R/'evidence.json'),'error':repr(exc)}),flush=True);raise

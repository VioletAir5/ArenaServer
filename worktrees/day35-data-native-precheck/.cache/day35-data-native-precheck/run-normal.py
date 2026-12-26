import hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback,xml.etree.ElementTree as ET
from pathlib import Path
S=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-data-native-precheck')
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
Binding=S/'.cache/day35-data-native-precheck/normal-binding.json'
FILES=json.loads(Binding.read_text())['source_pins']
R=S/'.cache/day35-data-native-precheck'/('normal-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()))
R.mkdir(); E={'scope':'focused existing Debug UBSan; actual Service opt-in ACK integration with genuine1001 Playing recovered fixture; no six-process/public workload, not full fresh-header closure or Day35 acceptance','source_pins':FILES,'commands':[],'status':'running','pg':False,'fault_injection':False,'full_day35':False}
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
 row['log_sha256']=sha(log);save();assert 'runtime error:' not in log.read_text(errors='replace');assert row['rc']==0,(name,row['rc'],str(log));assert row['group_gone']
 return log
E['scope']='focused existing Debug UBSan;37 Service cases including real private WAL/1001 recovered Playing room ACK integration. No actual six-process/public workload or full1.2M performance acceptance; not full fresh-header closure.'
E['scope']=json.loads(Binding.read_text())['scope']
E['resources_before']=snapshot();save()
try:
 binding=json.loads(Binding.read_text());E['binding_sha256']=sha(Binding)
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=M,text=True).strip()==binding['base']
 checkpins(S);checkpins(M)
 assert {x[3:] for x in subprocess.check_output(['git','status','--porcelain'],cwd=M,text=True).splitlines()}==set(FILES)|set(binding.get('extra_m_pins',{}))
 log=run('build',['/usr/local/bin/cmake','--build',B,'--target','arena_lobby_room_coordinator_tests','--parallel','2','--verbose'],M,600)
 E['actual_compile_commands']=[x for x in log.read_text().splitlines() if ' -c ' in x and 'g++' in x]
 binary=B/'tests/lobby/arena_lobby_room_coordinator_tests';E['binary']=str(binary);E['binary_sha256']=sha(binary);save()
 run('tests',[binary,'--gtest_output=xml:'+str(R/'tests.xml')],M,240)
 xml=ET.parse(R/'tests.xml').getroot();cases=xml.findall('.//testcase')
 expected=set(re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)',(S/'tests/lobby/RoomCoordinatorTest.cpp').read_text()))
 assert {(x.get('classname'),x.get('name')) for x in cases}==expected
 assert len(cases)==binding['expected_tests']==57 and not xml.findall('.//failure') and not xml.findall('.//skipped') and int(xml.get('disabled','0'))==0
 E['tests_passed']=len(cases);E['case_names']=[x.get('name') for x in cases]
 E['binary_after_sha256']=sha(binary);assert E['binary_after_sha256']==E['binary_sha256']
 for c in E['commands']:assert 'runtime error:' not in (R/(c['name']+'.log')).read_text()
 checkpins(S);checkpins(M);E['resources_after']=snapshot();assert E['resources_before']==E['resources_after']
 E['status']='passed';save();print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'passed':len(cases),'actual_fresh_tus':len(E['actual_compile_commands'])}),flush=True)
except BaseException as exc:
 E['status']='failed';E['error']=repr(exc);E['traceback']=traceback.format_exc();E['resources_after']=snapshot();save();print(json.dumps({'evidence':str(R/'evidence.json'),'error':repr(exc)}),flush=True);raise

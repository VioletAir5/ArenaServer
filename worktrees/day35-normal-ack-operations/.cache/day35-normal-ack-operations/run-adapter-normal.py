import hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback,xml.etree.ElementTree as ET
from pathlib import Path
S=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-normal-ack-operations')
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
Binding=S/'.cache/day35-normal-ack-operations/adapter-normal-binding.json'
FILES=json.loads(Binding.read_text())['source_pins']
R=S/'.cache/day35-normal-ack-operations'/('adapter-registered-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()))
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

E['scope']=json.loads(Binding.read_text())['scope'];E['resources_before']=snapshot();save()
try:
 binding=json.loads(Binding.read_text());E['binding_sha256']=sha(Binding)
 for q in [S,M]:
  assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=q,text=True).strip()==(binding['base'] if q==M else binding['source_base'])
  checkpins(q)
  assert {x[3:] for x in subprocess.check_output(['git','status','--porcelain'],cwd=q,text=True).splitlines()}==(set(FILES)|set(binding['extra_m_pins']) if q==M else set(FILES))
 run('configure',['/usr/local/bin/cmake','-S',M,'-B',B],M,120)
 log=run('build',['/usr/local/bin/cmake','--build',B,'--target','arena_normal_ack_operations_server_tests','ArenaLobby','--parallel','2','--verbose'],M,600)
 E['actual_compile_commands']=[x for x in log.read_text().splitlines() if ' -c ' in x and 'g++' in x]
 binary=B/'tests/lobby/arena_normal_ack_operations_server_tests';E['binary_sha256']=sha(binary)
 E['app_binary_sha256']=sha(B/'services/lobby/ArenaLobby')
 expected={a+'.'+b for a,b in re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)',(S/'tests/lobby/NormalAckOperationsServerTest.cpp').read_text())};assert len(expected)==13
 suites={x.split('.',1)[0] for x in expected};pattern='^('+'|'.join(sorted(suites))+r')\.'
 log=run('inventory',['/usr/local/bin/ctest','--show-only=json-v1','-R',pattern],B,30)
 inventory=json.loads(log.read_text());assert {x['name'] for x in inventory['tests']}==expected
 E['registered_cases']=sorted(expected);save()
 run('ctest',['/usr/local/bin/ctest','--test-dir',B,'-R',pattern,'--output-on-failure','--output-junit',R/'ctest.xml','--parallel','1'],B,180)
 xml=ET.parse(R/'ctest.xml').getroot();cases=xml.findall('.//testcase')
 assert len(cases)==13 and {x.get('name') for x in cases}==expected and not xml.findall('.//failure') and not xml.findall('.//skipped')
 assert all(x.get('status') in ['run','passed',None] for x in cases)
 E['tests_passed']=len(cases);E['app_binary_after_sha256']=sha(B/'services/lobby/ArenaLobby');assert E['app_binary_after_sha256']==E['app_binary_sha256'];E['binary_after_sha256']=sha(binary);assert E['binary_after_sha256']==E['binary_sha256']
 checkpins(S);checkpins(M);E['resources_after']=snapshot();assert E['resources_after']==E['resources_before'];E['status']='passed';save()
 print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'registered_passed':len(cases),'fresh_tus':len(E['actual_compile_commands'])}),flush=True)
except BaseException as exc:
 E.update(status='failed',error=repr(exc),traceback=traceback.format_exc(),resources_after=snapshot());save();print(json.dumps({'evidence':str(R/'evidence.json'),'error':repr(exc)}),flush=True);raise

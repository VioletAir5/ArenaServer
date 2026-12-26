import hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback,xml.etree.ElementTree as ET
from pathlib import Path
S=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-app-rpc-config')
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
Binding=S/'.cache/day35-app-rpc-config/normal-binding.json'
FILES=json.loads(Binding.read_text())['source_pins']
R=S/'.cache/day35-app-rpc-config'/('normal-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()))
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
E['scope']=json.loads(Binding.read_text())['scope'];E['resources_before']=snapshot();save()
try:
 binding=json.loads(Binding.read_text());E['binding_sha256']=sha(Binding);checkpins(S);checkpins(M)
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=M,text=True).strip()==binding['base']
 for f,h in binding['overlay_pins'].items():assert sha(M/f)==h
 assert {x[3:] for x in subprocess.check_output(['git','status','--porcelain'],cwd=M,text=True).splitlines()}==set(FILES)|set(binding['overlay_pins'])
 log=run('build',['/usr/local/bin/cmake','--build',B,'--target','arena_room_worker_tests','arena_gateway_test_support','ArenaServer','ArenaLobby','ArenaRoom','--parallel','2','--verbose'],M,1200)
 E['actual_compile_commands']=[x for x in log.read_text().splitlines() if ' -c ' in x and 'g++' in x]
 command=next(x for x in json.loads((B/'compile_commands.json').read_text()) if x['file'].endswith('/tests/gateway/net/PacketPolicyTest.cpp'))
 argv=shlex.split(command['command']);argv[argv.index('-o')+1]=str(R/'PacketPolicyTest.o');argv+=['-MD','-MF',str(R/'PacketPolicyTest.d')];run('compile-policy',argv,command['directory'],180)
 link=shlex.split((B/'tests/CMakeFiles/arena_tests.dir/link.txt').read_text());link=[x for x in link if not x.endswith('.o') and x!='-Wl,--wrap=timerfd_create'];link.insert(link.index('-o'),str(R/'PacketPolicyTest.o'));link[link.index('-o')+1]=str(R/'policy-tests');link+=['-Wl,-Map,'+str(R/'link.map')];run('link-policy',link,B/'tests',120)
 E['standalone_link_scope']='Exact PacketPolicy TU from monolithic recipe; unrelated EventLoop wrapper-owner objects omitted; existing Debug/UBSan/no-pie and production libs retained.'
 runs=[('worker-tests',B/'tests/room/arena_room_worker_tests',S/'tests/room/RoomWorkerTest.cpp',35),('policy-tests',R/'policy-tests',S/'tests/gateway/net/PacketPolicyTest.cpp',14)]
 paths=[x[1] for x in runs]+[B/'services/gateway/app/ArenaServer',B/'services/lobby/ArenaLobby',B/'services/room/worker/ArenaRoom'];E['binaries']={str(p):sha(p) for p in paths};E['tests_passed']=0;E['case_names']={};save()
 for name,binary,source,count in runs:
  xmlpath=R/(name+'.xml');run(name,[binary,'--gtest_output=xml:'+str(xmlpath)],M,180)
  xml=ET.parse(xmlpath).getroot();cases=xml.findall('.//testcase');expected=set(re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)',source.read_text()))
  assert {(x.get('classname'),x.get('name')) for x in cases}==expected and len(cases)==count and not xml.findall('.//failure') and not xml.findall('.//skipped') and int(xml.get('disabled','0'))==0
  E['tests_passed']+=len(cases);E['case_names'][name]=[x.get('name') for x in cases];save()
 run('startup-invalid',['python3','-B',S/'tests/gateway/net/ApplicationLifecycleIntegrationTest.py',B/'services/gateway/app/ArenaServer','invalid','--lobby',B/'services/lobby/ArenaLobby','--room',B/'services/room/worker/ArenaRoom'],M,240);E['actual_gateway_lobby_room_invalid_matrices']=True
 assert E['tests_passed']==49
 E['binaries_after']={p:sha(p) for p in E['binaries']};assert E['binaries']==E['binaries_after'];checkpins(S);checkpins(M)
 for f,h in binding['overlay_pins'].items():assert sha(M/f)==h
 E['resources_after']=snapshot();assert E['resources_after']==E['resources_before'];E['status']='passed';save();print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'cases':E['tests_passed'],'actual3roleinvalid':True,'fresh_tus':len(E['actual_compile_commands'])+1}),flush=True)
except BaseException as exc:
 E.update(status='failed',error=repr(exc),traceback=traceback.format_exc(),resources_after=snapshot());save();print(json.dumps({'evidence':str(R/'evidence.json'),'error':repr(exc)}),flush=True);raise

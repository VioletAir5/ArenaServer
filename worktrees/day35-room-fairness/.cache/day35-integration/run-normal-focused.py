from pathlib import Path
import hashlib,json,subprocess,time,os,signal,urllib.request
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
build=root/'build'; out=root/'.cache/day35-integration'/time.strftime('normal-%Y%m%d-%H%M%S');out.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def validation_artifacts():
 import shlex
 binaries=[build/'tests/room/arena_room_worker_tests',build/'tests/lobby/arena_lobby_room_coordinator_tests',build/'tests/lobby/arena_lobby_authority_tests',build/'tests/lobby/arena_verified_session_tests',build/'services/room/worker/ArenaRoom']
 targets=[('tests/room','arena_room_worker_tests'),('tests/lobby','arena_lobby_room_coordinator_tests'),('tests/lobby','arena_lobby_authority_tests'),('tests/lobby','arena_verified_session_tests'),('services/room/worker','ArenaRoom')]
 links={};libraries={}
 for base,target in targets:
  cwd=build/base;f=cwd/'CMakeFiles'/(target+'.dir')/'link.txt';argv=shlex.split(f.read_text());links[target]=argv
  for item in argv:
   if item.endswith('.a') or '.so' in item:
    path=(cwd/item).resolve() if not Path(item).is_absolute() else Path(item)
    if path.is_file():libraries[str(path)]=sha(path)
 generated={str(f):sha(f) for f in build.rglob('*.h') if '/generated/' in str(f)}
 return {'binaries':{str(f):sha(f) for f in binaries},'libraries':libraries,'generated_headers':generated,'link_argv':links,'compile_commands_sha256':sha(build/'compile_commands.json')}
tracked=subprocess.check_output(['git','ls-files','-z'],cwd=root).decode().split('\0')
paths=[p for p in tracked if p and (Path(p).suffix in ('.h','.hpp','.cpp','.c','.proto','.py') or Path(p).name=='CMakeLists.txt')]
before={p:sha(root/p) for p in paths}
evidence={'stage':'started','source_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'scope':'normal CMake Debug UBSan RPC/Postgres-enabled focused component regression and real Room executable smoke; not full Day35 performance acceptance','source_hashes_before':before,'out':str(out),'accepted':False}
def save(): (out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n')
def run(label,args,timeout):
 if label=='ctest':
  evidence['artifacts_before_tests']=validation_artifacts();save()
 t=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(args,cwd=root,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  print(json.dumps({'stage':label,'pid':p.pid,'out':str(out)}),flush=True)
  try:rc=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
 evidence[label]={'argv':args,'rc':rc,'seconds':time.monotonic()-t,'pid_gone':not Path('/proc/'+str(p.pid)).exists()};save()
 if rc:raise RuntimeError(label+' failed: '+str(rc))
 return p
save()
try:
 targets=['arena_room_worker_tests','arena_lobby_room_coordinator_tests','arena_lobby_authority_tests','arena_verified_session_tests','ArenaRoom']
 run('build',['cmake','--build',str(build),'--parallel','2','--target']+targets,1800)
 inventory=subprocess.run(['ctest','--test-dir',str(build),'--show-only=json-v1'],cwd=root,capture_output=True,text=True,check=True)
 (out/'ctest-inventory.json').write_text(inventory.stdout);(out/'ctest-inventory.stderr').write_text(inventory.stderr)
 data=json.loads(inventory.stdout)
 bins={str(build/'tests/room/arena_room_worker_tests'),str(build/'tests/lobby/arena_lobby_room_coordinator_tests'),str(build/'tests/lobby/arena_lobby_authority_tests'),str(build/'tests/lobby/arena_verified_session_tests')}
 selected=[t['name'] for t in data['tests'] if t.get('command') and t['command'][0] in bins]
 from collections import Counter
 expected_by_binary={str(build/'tests/room/arena_room_worker_tests'):27,str(build/'tests/lobby/arena_lobby_room_coordinator_tests'):19,str(build/'tests/lobby/arena_lobby_authority_tests'):25,str(build/'tests/lobby/arena_verified_session_tests'):25}
 actual_by_binary=Counter(t['command'][0] for t in data['tests'] if t.get('command') and t['command'][0] in bins)
 assert actual_by_binary==expected_by_binary,(actual_by_binary,expected_by_binary)
 assert len(selected)==96 and len(set(selected))==96, 'registered test count changed'
 evidence['expected_tests_by_binary']=expected_by_binary
 evidence['expected_tests']=selected;save()
 import re,xml.etree.ElementTree as ET
 pattern='^('+'|'.join(re.escape(n) for n in selected)+')$'
 run('ctest',['ctest','--test-dir',str(build),'--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'junit.xml'),'-R',pattern],300)
 tests=ET.parse(out/'junit.xml').getroot().findall('.//testcase')
 assert len(tests)==len(selected),(len(tests),len(selected))
 assert Counter(t.attrib['name'] for t in tests)==Counter(selected), 'JUnit names differ from exact registered selection'
 evidence['artifacts_after_ctest']=validation_artifacts();evidence['artifacts_stable_after_ctest']=evidence['artifacts_before_tests']==evidence['artifacts_after_ctest'];assert evidence['artifacts_stable_after_ctest']
 assert not [t for t in tests if t.find('failure') is not None or t.find('error') is not None or t.find('skipped') is not None], 'nonpass test'
 evidence['passed_tests']=len(tests)
 binary=build/'services/room/worker/ArenaRoom';evidence['room_binary_sha256']=sha(binary)
 smoke=[]
 for case,extras,expected in [('valid',{'ARENA_ROOM_COMPUTE_THREADS':'2','ARENA_ROOM_MAX_ROOM_JOBS':'2','ARENA_ROOM_MESSAGE_BUDGET':'64'},0),('invalid_cpu',{'ARENA_ROOM_COMPUTE_THREADS':'1'},2),('invalid_budget',{'ARENA_ROOM_MESSAGE_BUDGET':'0'},2)]:
  state=out/('state-'+case);state.mkdir();env=os.environ.copy();env.update({'ARENA_ROOM_PORT':'0','ARENA_HEALTH_PORT':'0','ARENA_NODE_ID':'day35-smoke','ARENA_ROOM_TOKEN':'S'*48,'ARENA_ROOM_STATE_DIR':str(state)})
  env.pop('ARENA_RUNTIME_CONFIG',None);env.update(extras)
  logpath=out/('room-'+case+'.log')
  with logpath.open('w') as log:
   p=subprocess.Popen([str(binary)],env=env,cwd=root,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
   t=time.monotonic();ready=False
   if expected==0:
    while time.monotonic()-t<15 and p.poll() is None:
     lines=logpath.read_text().splitlines()
     for line in lines:
      try:row=json.loads(line)
      except ValueError:continue
      if row.get('state')=='listening':
       try:
        with urllib.request.urlopen('http://127.0.0.1:'+str(row['health_port'])+'/health/ready',timeout=.2) as response:ready=response.status==200
       except Exception:pass
     if ready:break
     time.sleep(.01)
    p.send_signal(signal.SIGTERM)
   try:rc=p.wait(timeout=20)
   except subprocess.TimeoutExpired:
    os.killpg(p.pid,signal.SIGKILL);p.wait();raise RuntimeError('Room smoke did not drain: '+case)
  assert rc==expected,(case,rc,expected)
  if expected==0:
   assert ready, 'actual Room never ready'
   rows=[json.loads(line) for line in logpath.read_text().splitlines() if line.startswith('{')]
   ended=next(row for row in rows if row.get('state')=='stopped')
   assert all(ended[k]==0 for k in ['active','journal_pending','rpc_active','rpc_peers','pending_bytes','pending_operations','computing']),ended
   assert ended['journal_closed'] and not ended['completion_failed'],ended
  smoke.append({'case':case,'rc':rc,'ready':ready,'pid_gone':not Path('/proc/'+str(p.pid)).exists()})
 evidence['process_smoke']=smoke
 evidence['artifacts_after_smoke']=validation_artifacts();evidence['artifacts_stable_after_smoke']=evidence['artifacts_before_tests']==evidence['artifacts_after_smoke'];assert evidence['artifacts_stable_after_smoke']
 evidence['normal_build_configuration']=[line for line in (build/'CMakeCache.txt').read_text().splitlines() if line.startswith('CMAKE_BUILD_TYPE:') or (line.startswith('ARENA_') and any(key in line.split('=')[0] for key in ['SANIT','RPC','POSTGRES']))]
 evidence['source_hashes_after']={p:sha(root/p) for p in paths};evidence['sources_unchanged']=before==evidence['source_hashes_after'];assert evidence['sources_unchanged']
 evidence['stage']='passed';evidence['accepted']=True;save();print(json.dumps({'out':str(out),'accepted':True,'passed_tests':len(tests),'smoke_cases':len(smoke)}),flush=True)
except Exception as error:
 evidence['stage']='failed';evidence['error']=repr(error);save();raise
from pathlib import Path
import re
import hashlib,json,subprocess,time,os,signal,urllib.request
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
build=root/'build'; out=root/'.cache/day35-integration/integrated-archive-20261104-235341'
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
exec((root/'.cache/day35-integration/integrated-artifacts.py').read_text())
os.environ['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1'
assert not os.environ.get('LD_PRELOAD'), 'unexpected preload'
tracked=subprocess.check_output(['git','ls-files','-z'],cwd=root).decode().split('\0')
paths=[p for p in tracked if p and (Path(p).suffix in ('.h','.hpp','.cpp','.c','.proto','.py') or Path(p).name=='CMakeLists.txt')]
before={p:sha(root/p) for p in paths}
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()=='aa2c3b855edd466be59e82a6e9ba69b353c61ff9'
assert subprocess.check_output(['git','status','--short'],cwd=root,text=True).strip()==''
evidence=json.loads((out/'inventory-precheck-failure.json').read_text())
assert before==evidence['source_hashes_before']
evidence['inventory_precheck_failure']=evidence.pop('error')
evidence['stage']='resumed_after_inventory_precheck';evidence['accepted']=False
evidence['scope']='normal integrated CMake gcc15 Debug UBSan RPC/Postgres-enabled175 component cases plus2actualarchitecture contracts and3realRoomsmoke; not fullsuite/ASan/TSan/performance acceptance'
evidence['resume_reason']='Root approved actual8binary175case inventory; reuse exact successful normal build, no test has run in previous precheck.'

def save(): (out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n')
def run(label,args,timeout):
 if label=='ctest':
  evidence['artifacts_before_tests']=validation_artifacts();save()
 t=time.monotonic();owned={}
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(args,cwd=root,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  print(json.dumps({'stage':label,'pid':p.pid,'out':str(out)}),flush=True)
  while p.poll() is None:
   owned_snapshot(p.pid,owned)
   if time.monotonic()-t>timeout:
    evidence['forced']=True;os.killpg(p.pid,signal.SIGTERM)
    try:p.wait(timeout=10)
    except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
    break
   time.sleep(.1)
  rc=p.wait();remain=owned_snapshot(p.pid,owned);drain=time.monotonic()+2
  while remain and time.monotonic()<drain:
   time.sleep(.02);remain=owned_snapshot(p.pid,owned)
 evidence[label]={'argv':args,'rc':rc,'seconds':time.monotonic()-t,'pid_gone':not Path('/proc/'+str(p.pid)).exists(),'observed_owned_pids':sorted(owned),'all_owned_pids_gone':not remain,'remaining':remain};save()
 assert not remain, 'owned processes did not finish'
 if rc:raise RuntimeError(label+' failed: '+str(rc))
 return p
save()
try:
 targets=['arena_room_worker_tests','arena_lobby_room_coordinator_tests','arena_lobby_authority_tests','arena_verified_session_tests','arena_room_archive_migration_tests','arena_lobby_replay_store_tests','arena_room_migration_tests','arena_lobby_replay_tests','ArenaRoom']
 binary_specs=[('tests/room','arena_room_worker_tests'),('tests/lobby','arena_lobby_room_coordinator_tests'),('tests/lobby','arena_lobby_authority_tests'),('tests/lobby','arena_verified_session_tests'),('tests/lobby','arena_room_archive_migration_tests'),('tests/lobby','arena_lobby_replay_store_tests'),('tests/lobby','arena_room_migration_tests'),('tests/lobby','arena_lobby_replay_tests'),('services/room/worker','ArenaRoom')]
 target_specs=binary_specs
 assert evidence['build']['rc']==0 and evidence['configure']['rc']==0
 assert evidence['build']['all_owned_pids_gone'] and evidence['configure']['all_owned_pids_gone']
 assert not evidence['forced']
 evidence['resumed_artifacts_match_compiled_closure']=validation_artifacts()==json.loads((out/'build-mapping-preflight.json').read_text())
 assert evidence['resumed_artifacts_match_compiled_closure']
 inventory=subprocess.run(['ctest','--test-dir',str(build),'--show-only=json-v1'],cwd=root,capture_output=True,text=True,check=True)
 (out/'ctest-inventory.json').write_text(inventory.stdout);(out/'ctest-inventory.stderr').write_text(inventory.stderr)
 data=json.loads(inventory.stdout)
 bins={str(build/base/name) for base,name in binary_specs if name!='ArenaRoom'}
 selected=[t['name'] for t in data['tests'] if t.get('command') and t['command'][0] in bins]
 from collections import Counter
 expected_by_binary={str(build/base/name):count for (base,name),count in zip(binary_specs[:-1],[27,19,25,25,13,19,33,14])}
 actual_by_binary=Counter(t['command'][0] for t in data['tests'] if t.get('command') and t['command'][0] in bins)
 assert actual_by_binary==expected_by_binary,(actual_by_binary,expected_by_binary)
 assert len(selected)==175 and len(set(selected))==175, 'registered component test count changed'
 evidence['expected_tests_by_binary']=expected_by_binary
 evidence['expected_component_tests']=list(selected)
 architecture_declared=re.findall(r'add_test\(NAME\s+([A-Za-z0-9_]+)',(root/'tests/architecture/CMakeLists.txt').read_text())
 architecture=[t['name'] for t in data['tests'] if t['name'] in architecture_declared]
 assert architecture_declared and set(architecture)==set(architecture_declared) and len(architecture)==len(architecture_declared), 'actual architecture registration mismatch'
 evidence['expected_architecture_tests']=architecture
 selected+=architecture
 assert len(selected)==len(set(selected)), 'duplicate registered tests'

 evidence['expected_tests']=selected;save()
 import re,xml.etree.ElementTree as ET
 pattern='^('+'|'.join(re.escape(n) for n in selected)+')$'
 run('ctest',['ctest','--test-dir',str(build),'--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'junit.xml'),'-R',pattern],300)
 tests=ET.parse(out/'junit.xml').getroot().findall('.//testcase')
 assert len(tests)==len(selected),(len(tests),len(selected))
 assert Counter(t.attrib['name'] for t in tests)==Counter(selected), 'JUnit names differ from exact registered selection'
 evidence['artifacts_after_ctest']=validation_artifacts();evidence['artifacts_stable_after_ctest']=evidence['artifacts_before_tests']==evidence['artifacts_after_ctest'];assert evidence['artifacts_stable_after_ctest']
 assert not [t for t in tests if t.find('failure') is not None or t.find('error') is not None or t.find('skipped') is not None], 'nonpass test'
 evidence['passed_tests']=len(tests);evidence['passed_components']=len(evidence['expected_component_tests']);evidence['passed_architecture']=len(evidence['expected_architecture_tests'])
 binary=build/'services/room/worker/ArenaRoom';evidence['room_binary_sha256']=sha(binary)
 smoke=[]
 for case,extras,expected in [('valid',{'ARENA_ROOM_COMPUTE_THREADS':'2','ARENA_ROOM_MAX_ROOM_JOBS':'2','ARENA_ROOM_MESSAGE_BUDGET':'64'},0),('invalid_cpu',{'ARENA_ROOM_COMPUTE_THREADS':'1'},2),('invalid_budget',{'ARENA_ROOM_MESSAGE_BUDGET':'0'},2)]:
  state=out/('state-'+case);state.mkdir();env=os.environ.copy();env.update({'ARENA_ROOM_PORT':'0','ARENA_HEALTH_PORT':'0','ARENA_NODE_ID':'day35-smoke','ARENA_ROOM_TOKEN':'S'*48,'ARENA_ROOM_STATE_DIR':str(state)})
  env.pop('ARENA_RUNTIME_CONFIG',None);env.update(extras)
  logpath=out/('room-'+case+'.log')
  with logpath.open('w') as log:
   p=subprocess.Popen([str(binary)],env=env,cwd=root,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
   t=time.monotonic();ready=False;owned={}
   owned_snapshot(p.pid,owned)
   if expected==0:
    while time.monotonic()-t<15 and p.poll() is None:
     owned_snapshot(p.pid,owned)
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
    evidence['forced']=True;os.killpg(p.pid,signal.SIGKILL);p.wait();raise RuntimeError('Room smoke did not drain: '+case)
  remaining=owned_snapshot(p.pid,owned);assert not remaining,('smoke owned PID remains',case,remaining)
  assert rc==expected,(case,rc,expected)
  if expected==0:
   assert ready, 'actual Room never ready'
   rows=[json.loads(line) for line in logpath.read_text().splitlines() if line.startswith('{')]
   ended=next(row for row in rows if row.get('state')=='stopped')
   assert all(ended[k]==0 for k in ['active','journal_pending','rpc_active','rpc_peers','pending_bytes','pending_operations','computing']),ended
   assert ended['journal_closed'] and not ended['completion_failed'],ended
  smoke.append({'case':case,'rc':rc,'ready':ready,'pid_gone':not Path('/proc/'+str(p.pid)).exists(),'observed_owned_pids':sorted(owned),'all_owned_pids_gone':not remaining})
 evidence['process_smoke']=smoke
 evidence['artifacts_after_smoke']=validation_artifacts();evidence['artifacts_stable_after_smoke']=evidence['artifacts_before_tests']==evidence['artifacts_after_smoke'];assert evidence['artifacts_stable_after_smoke']
 evidence['normal_build_configuration']=[line for line in (build/'CMakeCache.txt').read_text().splitlines() if line.startswith('CMAKE_BUILD_TYPE:') or (line.startswith('ARENA_') and any(key in line.split('=')[0] for key in ['SANIT','RPC','POSTGRES']))]
 evidence['source_hashes_after']={p:sha(root/p) for p in paths};evidence['sources_unchanged']=before==evidence['source_hashes_after'];assert evidence['sources_unchanged']
 assert not evidence['forced'];evidence['stage']='passed';evidence['accepted']=True;save();print(json.dumps({'out':str(out),'accepted':True,'passed_tests':len(tests),'smoke_cases':len(smoke)}),flush=True)
except Exception as error:
 evidence['source_hashes_on_failure']={p:sha(root/p) for p in paths};evidence['sources_unchanged_on_failure']=before==evidence['source_hashes_on_failure'];evidence['stage']='failed';evidence['error']=repr(error);save();raise
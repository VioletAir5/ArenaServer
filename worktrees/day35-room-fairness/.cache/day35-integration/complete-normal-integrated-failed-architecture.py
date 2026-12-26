from pathlib import Path
import json,hashlib,subprocess,time,os,signal,urllib.request,xml.etree.ElementTree as ET
from collections import Counter
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');build=root/'build';out=root/'.cache/day35-integration/integrated-archive-20261104-235341'
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
evidence=json.loads((out/'evidence.json').read_text());before=evidence['source_hashes_before'];paths=list(before)
binary_specs=target_specs=[('tests/room','arena_room_worker_tests'),('tests/lobby','arena_lobby_room_coordinator_tests'),('tests/lobby','arena_lobby_authority_tests'),('tests/lobby','arena_verified_session_tests'),('tests/lobby','arena_room_archive_migration_tests'),('tests/lobby','arena_lobby_replay_store_tests'),('tests/lobby','arena_room_migration_tests'),('tests/lobby','arena_lobby_replay_tests'),('services/room/worker','ArenaRoom')]
exec((root/'.cache/day35-integration/integrated-artifacts.py').read_text())
os.environ['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1'
assert not os.environ.get('LD_PRELOAD')
def save():(out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n')
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()==evidence['source_commit']
assert subprocess.check_output(['git','status','--short'],cwd=root,text=True).strip()==''
try:
 tests=ET.parse(out/'junit.xml').getroot().findall('.//testcase')
 assert Counter(t.attrib['name'] for t in tests)==Counter(evidence['expected_tests'])
 failures=[t.attrib['name'] for t in tests if t.find('failure') is not None or t.find('error') is not None]
 assert set(failures)==set(evidence['expected_architecture_tests']) and len(failures)==2
 assert not [t for t in tests if t.find('skipped') is not None]
 evidence['junit_exact_registered_identity']=True;evidence['passed_components']=175;evidence['failed_architecture']=failures;evidence['junit_counts']={'tests':len(tests),'pass':175,'fail':2,'skip':0}
 evidence['artifacts_after_ctest']=validation_artifacts();evidence['artifacts_stable_after_ctest']=evidence['artifacts_before_tests']==evidence['artifacts_after_ctest'];assert evidence['artifacts_stable_after_ctest'];save()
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
 assert not evidence['forced']
 evidence['git_status_after']=subprocess.check_output(['git','status','--short'],cwd=root,text=True).strip();assert not evidence['git_status_after']
 evidence['stage']='completed_with_architecture_failures';evidence['accepted']=False;evidence['verification_completed']=True
 save();print(json.dumps({'out':str(out),'passed_components':175,'failed_architecture':2,'smoke_cases':len(smoke),'artifacts_stable':True,'sources_unchanged':True,'accepted':False}),flush=True)
except Exception as error:
 evidence['completion_error']=repr(error);save();raise

from pathlib import Path
import subprocess,os,json,hashlib,time,signal,xml.etree.ElementTree as ET
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');build=root/'build-asan';out=root/'.cache/day35-integration'/time.strftime('coordinator-asan-green-%Y%m%d-%H%M%S');out.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
rels=['services/lobby/src/LobbyAuthority.cpp','services/lobby/include/lobby/LobbyAuthority.h','tests/lobby/LobbyAuthorityTest.cpp','tests/lobby/RoomCoordinatorTest.cpp']
before={p:sha(root/p) for p in rels}
env=os.environ.copy();env['ASAN_OPTIONS']='detect_leaks=1:halt_on_error=1:abort_on_error=1';env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1';env['LSAN_OPTIONS']='exitcode=23';env.pop('LD_PRELOAD',None)
evidence={'scope':'normal CMake ASan/UBSan/LSan entire registered Coordinator suite; no suppression, not full Day35 SLO','source_before':before,'accepted':False,'options':{k:env.get(k) for k in ['ASAN_OPTIONS','UBSAN_OPTIONS','LSAN_OPTIONS','LD_PRELOAD']},'steps':[]}
def save():(out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n')
def run(label,args,timeout):
 t=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(args,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  print(json.dumps({'stage':label,'pid':p.pid,'out':str(out)}),flush=True)
  forced=False
  try:rc=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   forced=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
 evidence['steps'].append({'label':label,'argv':args,'rc':rc,'seconds':time.monotonic()-t,'pid_gone':not Path('/proc/'+str(p.pid)).exists(),'forced':forced});save()
 if rc:raise RuntimeError(label+' failed '+str(rc))
save()
try:
 run('build',['cmake','--build',str(build),'--target','arena_lobby_room_coordinator_tests','--parallel','2'],600)
 binary=build/'tests/lobby/arena_lobby_room_coordinator_tests';evidence['binary_sha_before']=sha(binary)
 run('ctest',['ctest','--test-dir',str(build),'-R',r'^RoomCoordinator\.','--parallel','1','--output-on-failure','--no-tests=error','--output-junit',str(out/'junit.xml')],240)
 tests=ET.parse(out/'junit.xml').getroot().findall('.//testcase');assert len(tests)==19,len(tests)
 assert not [t for t in tests if any(t.find(k) is not None for k in ['failure','error','skipped'])]
 evidence['source_after']={p:sha(root/p) for p in rels};assert evidence['source_after']==before
 evidence['binary_sha_after']=sha(binary);assert evidence['binary_sha_after']==evidence['binary_sha_before']
 evidence.update(accepted=True,passed=19,skipped=0);save();print(json.dumps({'accepted':True,'passed':19,'out':str(out)}),flush=True)
except Exception as error:evidence['error']=repr(error);save();raise
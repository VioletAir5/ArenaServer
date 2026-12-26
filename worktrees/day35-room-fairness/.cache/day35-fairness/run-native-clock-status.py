from pathlib import Path
import os,sys,subprocess,tarfile,io,hashlib,shlex,json,time,signal
root=Path.cwd();built=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner');base='377c1e9733df4b5a85838c27843688b4912dc792';cache=root/'.cache/day35-fairness';out=cache/('native-clock-status-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
parentfd=lambda:len(list(Path('/proc/self/fd').iterdir()))
before_fd=parentfd(); started=time.monotonic(); evidence=dict(base_commit=base,scope='single-process native component diagnostic; trusted synthetic registry setup, real loopback RPC/Room kernels/three independent WALs; not Gateway/Auth/Postgres full-stack acceptance',performance_acceptance=False,p99_canonical_ack_ms=None,run_dir=str(out),parent_pid=os.getpid(),parent_fd_before=before_fd)
archive=subprocess.check_output(['git','archive',base,'shared','services','domain','CMakeLists.txt'],cwd=root)
checks={};diff=[]
with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
 for member in tar.getmembers():
  if not member.isfile():continue
  p=Path(member.name)
  if p.suffix not in ('.cpp','.c','.h','.hpp','.proto') and p.name!='CMakeLists.txt':continue
  data=tar.extractfile(member).read();checks[member.name]=hashlib.sha256(data).hexdigest()
  for name,tree in [('day35',root),('day34_built_source',built)]:
   local=tree/member.name
   if not local.is_file() or local.read_bytes()!=data:diff.append([name,member.name])
evidence['native_source_hashes']=checks;evidence['source_byte_differences']=diff
if diff:
 (out/'evidence.json').write_text(json.dumps(evidence,indent=2));raise SystemExit('native source differs from377; refusing existing libs')
source=cache/'native-clock-status.cpp';(out/'native-clock-status.cpp').write_bytes(source.read_bytes());evidence['harness_sha256']=sha(source)
build=built/'build/tests/lobby';flags=(build/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/flags.make').read_text();opts={}
for line in flags.splitlines():
 if ' = ' in line:
  key,value=line.split(' = ',1);opts[key]=shlex.split(value)
compile=['/usr/bin/g++-15']+opts['CXX_DEFINES']+opts['CXX_INCLUDES']+opts['CXX_FLAGS']+['-c',str(source),'-o',str(out/'baseline.o')]
link=shlex.split((build/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt').read_text());link[link.index('CMakeFiles/arena_lobby_room_coordinator_tests.dir/RoomCoordinatorTest.cpp.o')]=str(out/'baseline.o');link[link.index('-o')+1]=str(out/'baseline')
link=[arg for arg in link if 'libgtest_main.a' not in arg]
libs={str((build/arg).resolve()):sha((build/arg).resolve()) for arg in link if arg.endswith(('.a','.so')) and (build/arg).is_file()};evidence['linked_library_hashes_before']=libs
counter_source=cache/'RoomCoordinator-status.cpp';counter_object=out/'RoomCoordinator-status.o';counter_compile=compile[:-4]+['-c',str(counter_source),'-o',str(counter_object)]
link.insert(link.index('-o'),str(counter_object))
evidence['instrumented_coordinator']=dict(base_source_sha256=sha(root/'services/lobby/src/RoomCoordinator.cpp'),instrumented_sha256=sha(counter_source),patch_sha256=sha(cache/'RoomCoordinator-status.patch'),observation_only=True,artifact='RoomCoordinator-status.cpp')
(out/'RoomCoordinator-status.cpp').write_bytes(counter_source.read_bytes());(out/'RoomCoordinator-status.patch').write_bytes((cache/'RoomCoordinator-status.patch').read_bytes())
native_source=cache/'Client-clock-status.cpp';native_object=out/'Client-clock-status.o';native_compile=compile[:-4]+['-c',str(native_source),'-o',str(native_object)]
link.insert(link.index('-o'),str(native_object))
evidence['instrumented_native_client']=dict(base_sha256=sha(root/'shared/src/rpc/Client.cpp'),instrumented_sha256=sha(native_source),patch_sha256=sha(cache/'Client-clock-status.patch'),observation_only=True)
(out/'Client-clock-status.cpp').write_bytes(native_source.read_bytes());(out/'Client-clock-status.patch').write_bytes((cache/'Client-clock-status.patch').read_bytes())
for label,cmd,cwd in [('compile-counter',counter_compile,root),('compile-native-observer',native_compile,root),('compile',compile,root),('link',link,build)]:
 t=time.monotonic()
 with (out/(label+'.log')).open('w') as log:r=subprocess.run(cmd,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,timeout=120)
 evidence[label]=dict(command=cmd,exit_code=r.returncode,elapsed=time.monotonic()-t)
 if r.returncode:
  evidence['stage']=label+' failed';(out/'evidence.json').write_text(json.dumps(evidence,indent=2));print((out/(label+'.log')).read_text()[-6000:]);raise SystemExit(r.returncode)
print(json.dumps({'stage':'compiled_real_component_baseline','dir':str(out),'native_sources_checked':len(checks)}),flush=True)
env=os.environ.copy();excluded=[]
for name in list(env):
 if name=='LD_PRELOAD' or name.startswith(('ARENA_TEST_CLOCK','ARENA_CLOCK_')):excluded.append(name);env.pop(name)
evidence['removed_test_clock_environment_names']=excluded;evidence['binary_sha256']=sha(out/'baseline');evidence['run_command']=[str(out/'baseline'),str(out)];evidence['diagnostic_only']=True;evidence['configuration']=dict(rooms=1000,hot_rooms=0,tick_period_ms=50,measurement_rounds=40,measurement_seconds=2,snapshot_after_last_due_ms=10,all_expected_due=40000,autoTicks=False,manual_absolute_monotonic_driver=True,capacity_maxRooms=1024,worker_maxInflight=32,coordinator_maxInflight=16,all1000_real_first_ticks_warmup=True,coordinator_maxBatch=128,client_maxInflight=256,coordinator_poll_ms=10,coordinator_probe_ms=200,registry_fixture_token_lifetime_seconds=3600,registry_fixture_transport_lease_seconds=3600,pending_reservation_budget_seconds=10,real_clock=True,synthetic_trusted_registry_only=True,physical_wals=3,normal_debug_ubsan_flags=opts['CXX_FLAGS'])
(out/'pre-run.json').write_text(json.dumps(evidence,indent=2)+'\n')
with (out/'run.log').open('w') as log:
 child=subprocess.Popen(evidence['run_command'],cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);evidence['native_pid']=child.pid
 print(json.dumps({'stage':'running','native_pid':child.pid,'dir':str(out)}),flush=True)
 try:rc=child.wait(timeout=240)
 except subprocess.TimeoutExpired:
  evidence['forced_termination']=True;os.killpg(child.pid,signal.SIGTERM)
  try:child.wait(timeout=10)
  except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
  rc=124
text=(out/'run.log').read_text();evidence['exit_code']=rc
lines=[s for s in text.splitlines() if s.startswith(('RESULT ','MEASUREMENT ','PROCESS ','DIAGNOSTIC_ERROR','BOOTSTRAP_COMPLETE','WARMUP ','ACTUAL_STATE ','[DEBUG-day35-profile] '))];evidence['summary_lines']=lines
result={}
for line in lines:
 if line.startswith('RESULT '):
  for item in line.split()[1:]:
   key,value=item.split('=',1);result[key]=int(value) if value.isdigit() else value
evidence['result']=result;evidence['expected_structural_red_observed']=rc==2 and result.get('ran')==1 and result.get('missing',0)>0 and result.get('closed')==1 and result.get('fd_before')==result.get('fd_after')
evidence['native_pid_gone']=not Path('/proc/'+str(child.pid)).exists();evidence['parent_fd_after']=parentfd();evidence['linked_library_hashes_after']={p:sha(Path(p)) for p in libs};evidence['linked_libraries_unchanged']=evidence['linked_library_hashes_after']==libs
evidence['native_sources_unchanged']=all(sha(built/p)==h and sha(root/p)==h for p,h in checks.items());evidence['wal_artifacts']={str(p.relative_to(out)):dict(bytes=p.stat().st_size,sha256=sha(p)) for p in (out/'state').rglob('*') if p.is_file()};evidence['elapsed_seconds']=time.monotonic()-started
(out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');print(json.dumps({k:v for k,v in evidence.items() if k not in ('native_source_hashes','linked_library_hashes_before','linked_library_hashes_after','wal_artifacts')}),flush=True)
raise SystemExit(0 if result.get('closed')==1 and evidence['native_pid_gone'] else 1)
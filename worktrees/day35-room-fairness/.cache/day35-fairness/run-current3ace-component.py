from pathlib import Path
import os,sys,subprocess,tarfile,io,hashlib,shlex,json,time,signal,threading,csv
assert len(sys.argv)==3 and sys.argv[1] in ('before','after') and sys.argv[2]=='--run','Explicit BEFORE/AFTER authorization required'
phase=sys.argv[1];root=Path.cwd();before_base='3ace7e994c8b23d8d22314165ac4615ddee9283e';after_base='4dea44f19aec45af86e4b544280e79e7a9aff2f9';base=before_base if phase=='before' else after_base;build=root/'build';cache=root/'.cache/day35-fairness';proposal=cache/'coalesced-pass-proposal'
manifest=json.loads((proposal/'manifest.json').read_text());co='services/lobby/src/RoomCoordinator.cpp'
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
expected_co=manifest['original_sha256'] if phase=='before' else manifest['candidate_sha256']
assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base,'HEAD not pinned authorized phase commit'
out=cache/(('current3ace-' if phase=='before' else 'current4dea-')+phase+'-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
parentfd=lambda:len(list(Path('/proc/self/fd').iterdir()))
e=dict(phase=phase,base_commit=base,expected_co_sha256=expected_co,scope='Normal Debug+UBSan ordinary single-IO1000-room component; real loopback kernels/3WAL; trusted synthetic registry. Not Gateway/Auth/PG or final Release SLO.',performance_acceptance=False,p99_canonical_ack_ms=None,run_dir=str(out),commands=[],parent_pid=os.getpid(),parent_fd_before=parentfd())
archive=subprocess.check_output(['git','archive',base,'shared','services','domain','CMakeLists.txt','CMakePresets.json'])
checks={}
with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
 for m in tar.getmembers():
  if not m.isfile():continue
  p=Path(m.name)
  if p.suffix not in ('.cpp','.cc','.c','.h','.hpp','.proto') and p.name not in ('CMakeLists.txt','CMakePresets.json'):continue
  data=tar.extractfile(m).read();expected=expected_co if m.name==co else hashlib.sha256(data).hexdigest()
  assert sha(root/m.name)==expected,'pinned source difference '+m.name
  checks[m.name]=expected
e['native_source_hashes_before']=checks;e['git_status_before']=subprocess.check_output(['git','status','--short'],text=True)
if phase=='after':
 changed=subprocess.check_output(['git','diff','--name-only',before_base,after_base],text=True).splitlines()
 assert changed==[co],changed
 committed_co=subprocess.check_output(['git','show',after_base+':'+co])
 assert hashlib.sha256(committed_co).hexdigest()==expected_co
 e['only_source_difference_between_commits']=changed
 e['paired_source_commits']={'before':before_base,'after':after_base}
for k,v in os.environ.items():
 if k=='LD_PRELOAD' or k.startswith(('ARENA_TEST_CLOCK','ARENA_CLOCK_')):assert not v,'raw-clock env not clean '+k
before_proof=None
if phase=='after':
 pointer=json.loads((proposal/'paired-before.json').read_text());before_proof=json.loads(Path(pointer['evidence']).read_text())
 assert pointer['sha256']==sha(pointer['evidence']) and before_proof['base_commit']==before_base and before_proof['phase']=='before'
 assert before_proof['sources_unchanged'] and before_proof['libraries_unchanged'] and before_proof['result'].get('closed')==1 and not before_proof.get('forced_termination')
 e['paired_before_evidence']=pointer
def save(): (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def command(label,cmd,cwd=root,timeout=180):
 t=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  try:p=subprocess.run(cmd,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,timeout=timeout);rc=p.returncode
  except subprocess.TimeoutExpired:rc=124
 row=dict(label=label,command=cmd,exit_code=rc,elapsed_seconds=time.monotonic()-t);e['commands'].append(row);save();print(json.dumps(row),flush=True)
 if rc:raise RuntimeError(label+' failed '+str(rc))
save();print(json.dumps({'directory':str(out),'phase':phase,'stage':'normal pinned phase CMake closure -j2'}),flush=True)
command('normal-build',['cmake','--build','build','--target','arena_lobby_room_coordinator_tests','-j2'],timeout=600)
fixture=cache/'current-native-baseline-20261104-201532/native-baseline.cpp';source=out/'native-baseline.cpp';source.write_bytes(fixture.read_bytes());e['harness_sha256']=sha(source)
where=build/'tests/lobby';opts={}
for line in (where/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/flags.make').read_text().splitlines():
 if ' = ' in line:k,v=line.split(' = ',1);opts[k]=shlex.split(v)
e['normal_flags']=opts;assert '-g' in opts['CXX_FLAGS'] and '-fsanitize=undefined' in opts['CXX_FLAGS']
assert not any(a.startswith('-O') and a!='-O0' for a in opts['CXX_FLAGS'])
compile=['/usr/bin/g++-15']+opts['CXX_DEFINES']+opts['CXX_INCLUDES']+opts['CXX_FLAGS']+['-c',str(source),'-o',str(out/'baseline.o')]
link=shlex.split((where/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt').read_text());link[link.index('CMakeFiles/arena_lobby_room_coordinator_tests.dir/RoomCoordinatorTest.cpp.o')]=str(out/'baseline.o');link[link.index('-o')+1]=str(out/'baseline');link=[a for a in link if 'libgtest_main.a' not in a]
libs={str((where/a).resolve()):sha((where/a).resolve()) for a in link if a.endswith(('.a','.so')) and (where/a).is_file()}
e['linked_library_hashes_before']=libs;e['normal_test_binary_sha256']=sha(where/'arena_lobby_room_coordinator_tests')
if before_proof:
 assert before_proof['harness_sha256']==e['harness_sha256'] and before_proof['normal_flags']==opts
 assert set(before_proof['linked_library_hashes_before'])==set(libs)
 differences=[p for p in libs if libs[p]!=before_proof['linked_library_hashes_before'][p]]
 assert differences==[str(build/'services/lobby/libarena_lobby_room_coordinator.a')],differences
 e['only_changed_library_vs_before']=differences
 expected_sources=dict(before_proof['native_source_hashes_before']);expected_sources[co]=expected_co
 assert expected_sources==checks,'non-Co source changed across pair'
command('compile',compile);command('link',link,cwd=where)
e['binary_sha256']=sha(out/'baseline');e['configuration']=dict(rooms=1000,hot_rooms=0,io_run_threads=1,maxRooms=1024,coordinator_maxInflight=16,autoTicks=False,manual_tick_period_ms=50,warmup_seconds=45,all1000_first_tick_required_before_measurement=True,measurement_rounds=40,measurement_seconds=2,all_expected_due_if_measured=40000,snapshot_after_final_due_ms=10,physical_wals=3,raw_clock=True,synthetic_trusted_registry_only=True)
e['run_command']=[str(out/'baseline'),str(out)];(out/'pre-run.json').write_text(json.dumps(e,indent=2)+'\n')
stop=threading.Event();clocks=[];child=None
def sampleclock():
 with (out/'raw-clocks.csv').open('w',newline='') as f:
  w=csv.writer(f);w.writerow(['realtime_ns','monotonic_ns','monotonic_raw_ns','rt_minus_mono_ns','mono_minus_raw_ns'])
  while not stop.is_set():
   r=time.clock_gettime_ns(time.CLOCK_REALTIME);m=time.clock_gettime_ns(time.CLOCK_MONOTONIC);raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
   row=[r,m,raw,r-m,m-raw];clocks.append(row);w.writerow(row);f.flush();stop.wait(.01)
observer=threading.Thread(target=sampleclock,daemon=True);observer.start()
try:
 with (out/'run.log').open('w') as log:
  child=subprocess.Popen(e['run_command'],stdout=log,stderr=subprocess.STDOUT,cwd=root,start_new_session=True);e['native_pid']=child.pid;save();print(json.dumps({'stage':'ordinary component native live','phase':phase,'pid':child.pid,'directory':str(out)}),flush=True)
  try:rc=child.wait(timeout=240)
  except subprocess.TimeoutExpired:
   e['forced_termination']=True;os.killpg(child.pid,signal.SIGTERM)
   try:child.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
   rc=124
finally:
 stop.set();observer.join(timeout=3)
 if child and child.poll() is None:
  os.killpg(child.pid,signal.SIGTERM);child.wait(timeout=10)
e['native_exit_code']=rc;text=(out/'run.log').read_text();e['summary_lines']=[line for line in text.splitlines() if line.startswith(('PROCESS ','BOOTSTRAP_COMPLETE','WARMUP ','ACTUAL_STATE ','MEASUREMENT ','RESULT ','DIAGNOSTIC_ERROR'))]
result={}
for line in e['summary_lines']:
 if line.startswith('RESULT '):
  for word in line.split()[1:]:
   k,v=word.split('=',1);result[k]=int(v) if v.isdigit() else v
e['result']=result;e['measurement_started']=bool(result.get('ran'));e['warmup_passed']=any(line.startswith('WARMUP ') for line in e['summary_lines'])
e['native_pid_gone']=not Path('/proc/'+str(child.pid)).exists();e['clock_samples']=len(clocks);e['max_abs_rt_minus_mono_step_ns']=max((abs(b[3]-a[3]) for a,b in zip(clocks,clocks[1:])),default=0);e['max_abs_mono_minus_raw_step_ns']=max((abs(b[4]-a[4]) for a,b in zip(clocks,clocks[1:])),default=0)
e['native_source_hashes_after']={n:sha(root/n) for n in checks};e['sources_unchanged']=e['native_source_hashes_after']==checks;e['linked_library_hashes_after']={p:sha(p) for p in libs};e['libraries_unchanged']=e['linked_library_hashes_after']==libs;e['parent_fd_after']=parentfd()
e['wal_artifacts']={str(p.relative_to(out)):dict(bytes=p.stat().st_size,sha256=sha(p)) for p in (out/'state').rglob('*') if p.is_file()}
save()
# Offline CRC-only room epoch/handoff audit after physical close, never AtomicJournal recovery.
if result.get('closed')==1:
 audit=root/'.cache/day35-fairness/audit-component-wal.py'
 with (out/'offline-wal-audit.log').open('w') as log:p=subprocess.run(['python3',str(audit),str(out)],stdout=log,stderr=subprocess.STDOUT,timeout=45)
 e['offline_wal_audit_exit_code']=p.returncode
 if p.returncode==0:e['epoch_churn']=json.loads((out/'offline-wal-summary.json').read_text())
complete=result.get('closed')==1 and result.get('fd_before')==result.get('fd_after') and e['native_pid_gone'] and not e.get('forced_termination') and e['sources_unchanged'] and e['libraries_unchanged'] and e.get('offline_wal_audit_exit_code')==0
e['diagnostic_completed_safely']=complete;save()
if phase=='before' and complete:
 (proposal/'paired-before.json').write_text(json.dumps(dict(evidence=str(out/'evidence.json'),sha256=sha(out/'evidence.json')),indent=2)+'\n')
print(json.dumps({k:e[k] for k in ('phase','run_dir','native_exit_code','warmup_passed','measurement_started','result','native_pid_gone','sources_unchanged','libraries_unchanged','clock_samples','max_abs_rt_minus_mono_step_ns','diagnostic_completed_safely')}),flush=True)
raise SystemExit(0 if complete else 1)

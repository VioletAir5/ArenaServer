from pathlib import Path
import os,sys,subprocess,tarfile,io,hashlib,shlex,json,time,signal,threading,csv,re
root=Path.cwd();base='69a3d2551a4b113aab8e0ccb17707f8c6acd4e89';build=root/'build';prepared=root/'.cache/day35-fairness/co-status-prepared69'
out=root/'.cache/day35-fairness'/('current69-co-status-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
target=root/'services/lobby/src/RoomCoordinator.cpp';original=target.read_bytes();manifest=json.loads((prepared/'manifest.json').read_text())
assert hashlib.sha256(original).hexdigest()==manifest['original_sha256']
assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base
e=dict(base_commit=base,scope='One temporary observed Coordinator TU, normal CMake dependency closure; same1000-room trusted component45s warmup. Not full stack or SLO acceptance.',performance_acceptance=False,p99_canonical_ack_ms=None,run_dir=str(out),commands=[],source_original_sha256=sha(target),source_observed_sha256=manifest['observed_sha256'],overlap_note=manifest['overlap_note'])
archive=subprocess.check_output(['git','archive',base,'shared','services','domain','CMakeLists.txt','CMakePresets.json'])
checks={}
with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
 for m in tar.getmembers():
  if not m.isfile():continue
  p=Path(m.name)
  if p.suffix not in ('.cpp','.cc','.c','.h','.hpp','.proto') and p.name not in ('CMakeLists.txt','CMakePresets.json'):continue
  data=tar.extractfile(m).read();assert (root/m.name).read_bytes()==data,'base source not69 '+m.name
  checks[m.name]=hashlib.sha256(data).hexdigest()
e['source_archive_hashes']=checks
where=build/'tests/lobby';linkpath=where/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt'
rawlink=shlex.split(linkpath.read_text());binary=where/'arena_lobby_room_coordinator_tests'
libpaths=[(where/x).resolve() for x in rawlink if x.endswith(('.a','.so')) and (where/x).is_file()]
beforelibs={str(p):sha(p) for p in libpaths};e['library_sha256_before']=beforelibs;e['normal_test_binary_before']=sha(binary)
for name in ['RoomCoordinator.original.cpp','RoomCoordinator.observed.cpp','co-only.patch','manifest.json']:
 (out/name).write_bytes((prepared/name).read_bytes())
e['parent_fd_before']=len(list(Path('/proc/self/fd').iterdir()))
def save(): (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def command(label,cmd,cwd=root,timeout=180):
 start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  try:p=subprocess.run(cmd,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,timeout=timeout);rc=p.returncode
  except subprocess.TimeoutExpired:rc=124
 row=dict(label=label,command=cmd,exit_code=rc,elapsed_seconds=time.monotonic()-start);e['commands'].append(row);save();print(json.dumps(row),flush=True)
 if rc:raise RuntimeError(label+' failed '+str(rc))
 return rc
source=out/'native-status.cpp';source.write_bytes((prepared/'native-status.cpp').read_bytes())
e['harness_sha256']=sha(source);save()
clockstop=threading.Event();clockrows=[];clockthread=None;child=None;diagnostic_error=None
def clocks():
 with (out/'raw-clocks.csv').open('w',newline='') as f:
  w=csv.writer(f);w.writerow(['realtime_ns','monotonic_ns','monotonic_raw_ns','rt_minus_mono_ns','mono_minus_raw_ns'])
  while not clockstop.is_set():
   rt=time.clock_gettime_ns(time.CLOCK_REALTIME);mo=time.clock_gettime_ns(time.CLOCK_MONOTONIC);raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
   row=[rt,mo,raw,rt-mo,mo-raw];clockrows.append(row);w.writerow(row);f.flush();clockstop.wait(.01)
print(json.dumps({'directory':str(out),'stage':'one-Co observation normal CMake -j2'}),flush=True)
try:
 for k,v in os.environ.items():
  if k=='LD_PRELOAD' or k.startswith(('ARENA_TEST_CLOCK','ARENA_CLOCK_')):assert not v,'raw-clock env not clean '+k
 target.write_bytes((prepared/'RoomCoordinator.observed.cpp').read_bytes())
 command('observed-normal-build',['cmake','--build','build','--target','arena_lobby_room_coordinator_tests','-j2'],timeout=600)
 e['library_sha256_observed']={str(p):sha(p) for p in libpaths};e['normal_test_binary_observed']=sha(binary)
 e['source_observed_actual_sha256']=sha(target);assert e['source_observed_actual_sha256']==manifest['observed_sha256']
 opts={}
 for line in (where/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/flags.make').read_text().splitlines():
  if ' = ' in line:k,v=line.split(' = ',1);opts[k]=shlex.split(v)
 e['normal_debug_ubsan_flags']=opts['CXX_FLAGS'];assert '-fsanitize=undefined' in opts['CXX_FLAGS'] and '-g' in opts['CXX_FLAGS']
 compile=['/usr/bin/g++-15']+opts['CXX_DEFINES']+opts['CXX_INCLUDES']+opts['CXX_FLAGS']+['-c',str(source),'-o',str(out/'baseline.o')]
 link=rawlink[:];link[link.index('CMakeFiles/arena_lobby_room_coordinator_tests.dir/RoomCoordinatorTest.cpp.o')]=str(out/'baseline.o');link[link.index('-o')+1]=str(out/'baseline');link=[x for x in link if 'libgtest_main.a' not in x]
 command('compile-helper',compile);command('link-helper',link,cwd=where)
 e['diagnostic_binary_sha256']=sha(out/'baseline');e['configuration']=dict(rooms=1000,hot_rooms=0,coordinator_maxInflight=16,maxRooms=1024,warmup_seconds=45,manual_period_ms=50,physical_wals=3,real_clock=True,reset_after_bootstrap=True,dump_before_stop=True,no_profiler=True)
 save();clockthread=threading.Thread(target=clocks,daemon=True);clockthread.start()
 with (out/'run.log').open('w') as log:
  child=subprocess.Popen([str(out/'baseline'),str(out)],stdout=log,stderr=subprocess.STDOUT,start_new_session=True);e['native_pid']=child.pid;save();print(json.dumps({'stage':'one-Co diagnostic native live','pid':child.pid,'directory':str(out)}),flush=True)
  try:rc=child.wait(timeout=240)
  except subprocess.TimeoutExpired:
   e['forced_termination']=True;os.killpg(child.pid,signal.SIGTERM)
   try:child.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
   rc=124
 e['native_exit_code']=rc;e['native_pid_gone']=not Path('/proc/'+str(child.pid)).exists()
 logtext=(out/'run.log').read_text();e['summary_lines']=[l for l in logtext.splitlines() if l.startswith(('PROCESS ','BOOTSTRAP_COMPLETE','ACTUAL_STATE ','WARMUP ','DIAGNOSTIC_ERROR','MEASUREMENT ','RESULT '))]
 result={}
 for line in e['summary_lines']:
  if line.startswith('RESULT '):
   for t in line.split()[1:]:
    k,v=t.split('=',1);result[k]=int(v) if v.isdigit() else v
 e['result']=result
 totals={}
 for line in logtext.splitlines():
  if '[DEBUG-day35-co] total ' not in line:continue
  fields=dict(re.findall(r'(\w+)=([^\s]+)',line))
  totals.setdefault(fields['boundary'],[]).append(fields)
 e['diagnostic_totals']=totals
 e['observed_source_stable_during_run']=sha(target)==manifest['observed_sha256']
 e['libraries_stable_during_run']={str(p):sha(p) for p in libpaths}==e['library_sha256_observed']
except BaseException as ex:
 diagnostic_error=str(ex);e['diagnostic_error']=diagnostic_error;print(json.dumps({'diagnostic_error':diagnostic_error}),flush=True)
finally:
 clockstop.set()
 if clockthread:clockthread.join(timeout=3)
 if child and child.poll() is None:
  os.killpg(child.pid,signal.SIGTERM)
  try:child.wait(timeout=10)
  except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
 e['clock_samples']=len(clockrows);e['max_abs_rt_minus_mono_step_ns']=max((abs(b[3]-a[3]) for a,b in zip(clockrows,clockrows[1:])),default=0)
 e['max_abs_mono_minus_raw_step_ns']=max((abs(b[4]-a[4]) for a,b in zip(clockrows,clockrows[1:])),default=0)
 target.write_bytes(original);e['source_restored_before_rebuild']=sha(target)==e['source_original_sha256'];save()
 print(json.dumps({'stage':'Co exact source restored; normal restoration -j2 build','directory':str(out)}),flush=True)
 try:command('restore-normal-build',['cmake','--build','build','--target','arena_lobby_room_coordinator_tests','-j2'],timeout=600)
 except BaseException as ex:e['restoration_build_error']=str(ex)
 e['library_sha256_restored']={str(p):sha(p) for p in libpaths}
 e['libraries_exactly_restored']=beforelibs==e['library_sha256_restored'];e['normal_test_binary_after_restore']=sha(binary);e['normal_test_binary_exactly_restored']=e['normal_test_binary_after_restore']==e['normal_test_binary_before']
 e['all_native_sources_exactly_restored']=all(sha(root/n)==h for n,h in checks.items());e['git_status_after']=subprocess.check_output(['git','status','--short'],text=True)
 e['parent_fd_after']=len(list(Path('/proc/self/fd').iterdir()));save()
print(json.dumps({k:e.get(k) for k in ('run_dir','native_pid','native_exit_code','result','native_pid_gone','clock_samples','max_abs_rt_minus_mono_step_ns','libraries_exactly_restored','normal_test_binary_exactly_restored','all_native_sources_exactly_restored','git_status_after','diagnostic_error')}),flush=True)
raise SystemExit(0 if not diagnostic_error and e.get('result',{}).get('closed')==1 and e.get('native_pid_gone') and e['libraries_exactly_restored'] and e['normal_test_binary_exactly_restored'] and e['all_native_sources_exactly_restored'] else 1)

from pathlib import Path
import os,sys,subprocess,tarfile,io,hashlib,shlex,json,time,signal,threading,csv
if sys.argv[1:]!=['--run']:raise SystemExit('Prepared only. Use --run after root releases the diagnostic window.')
root=Path.cwd();base='69a3d2551a4b113aab8e0ccb17707f8c6acd4e89';build=root/'build';cache=root/'.cache/day35-fairness'
out=cache/('current69-native-profile-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
fd=lambda:len(list(Path('/proc/self/fd').iterdir()))
started=time.monotonic();e=dict(base_commit=base,run_dir=str(out),parent_pid=os.getpid(),parent_fd_before=fd(),performance_acceptance=False,p99_canonical_ack_ms=None,diagnostic_only=True,scope='Current69 normal Debug+UBSan component diagnostic,1000 manual rooms/1000 trusted registry players,real loopback kernels and3WALs. Not Gateway/Auth/Postgres or Release SLO acceptance.',commands=[])
assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base
archive=subprocess.check_output(['git','archive',base,'shared','services','domain','CMakeLists.txt','CMakePresets.json'])
checks={};differences=[]
with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
 for member in tar.getmembers():
  if not member.isfile():continue
  p=Path(member.name)
  if p.suffix not in ('.cpp','.cc','.c','.h','.hpp','.proto') and p.name not in ('CMakeLists.txt','CMakePresets.json'):continue
  data=tar.extractfile(member).read();checks[member.name]=hashlib.sha256(data).hexdigest()
  if not (root/member.name).is_file() or (root/member.name).read_bytes()!=data:differences.append(member.name)
e['native_source_hashes_before']=checks;e['source_archive_differences']=differences
assert not differences,'Native source differs from69; refusing profile'
for k in os.environ:
 if k=='LD_PRELOAD' or k.startswith(('ARENA_TEST_CLOCK','ARENA_CLOCK_')):
  assert not os.environ[k], 'Raw-clock profiling env not clean: '+k
def save(): (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def command(label,cmd,cwd=root,timeout=180):
 t=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  try:p=subprocess.run(cmd,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,timeout=timeout);code=p.returncode
  except subprocess.TimeoutExpired:code=124
 row=dict(label=label,command=cmd,exit_code=code,elapsed_seconds=time.monotonic()-t);e['commands'].append(row);save();print(json.dumps(row),flush=True)
 if code and label in ('normal-build','compile','link'):print((out/(label+'.log')).read_text()[-14000:]);raise SystemExit(code)
 return code
(out/'pre-build.json').write_text(json.dumps(e,indent=2)+'\n');print(json.dumps({'directory':str(out),'stage':'normal current69 CMake closure -j2'}),flush=True)
command('normal-build',['cmake','--build','build','--target','arena_lobby_room_coordinator_tests','-j2'],timeout=600)
source=out/'native-profile.cpp';source.write_bytes((cache/'current69-profile-prepared/native-profile.cpp').read_bytes())
opts={}
for line in (build/'tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/flags.make').read_text().splitlines():
 if ' = ' in line:
  k,v=line.split(' = ',1);opts[k]=shlex.split(v)
e['normal_debug_ubsan_flags']=opts['CXX_FLAGS'];assert '-g' in opts['CXX_FLAGS'] and '-fsanitize=undefined' in opts['CXX_FLAGS']
assert not any(x.startswith('-O') and x not in ('-O0',) for x in opts['CXX_FLAGS'])
compile=['/usr/bin/g++-15']+opts['CXX_DEFINES']+opts['CXX_INCLUDES']+opts['CXX_FLAGS']+['-c',str(source),'-o',str(out/'baseline.o')]
where=build/'tests/lobby';link=shlex.split((where/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt').read_text())
link[link.index('CMakeFiles/arena_lobby_room_coordinator_tests.dir/RoomCoordinatorTest.cpp.o')]=str(out/'baseline.o')
link[link.index('-o')+1]=str(out/'baseline');link=[x for x in link if 'libgtest_main.a' not in x]
libs={str((where/x).resolve()):sha((where/x).resolve()) for x in link if x.endswith(('.a','.so')) and (where/x).is_file()}
e['linked_library_hashes_before']=libs;e['harness_sha256']=sha(source)
command('compile',compile);command('link',link,cwd=where)
# Save all project/static archive object compile provenance, including generated protobuf.
compiles=json.loads((build/'compile_commands.json').read_text());objects={}
for c in compiles:
 args=shlex.split(c['command']) if 'command' in c else c['arguments']
 if '-o' in args:
  obj=(Path(c['directory'])/args[args.index('-o')+1]).resolve()
  if obj.exists():objects[str(obj)]=dict(source=c['file'],source_sha256=sha(c['file']),object_sha256=sha(obj),command=c.get('command',args))
archive_objects={}
for lp in build.rglob('link.txt'):
 args=shlex.split(lp.read_text());cwd=lp.parents[2]
 if args and Path(args[0]).name in ('ar','gcc-ar','gcc-ar-15'):
  outputs=[str((cwd/a).resolve()) for a in args if a.endswith('.a')]
  if outputs and outputs[0] in libs:
   archive_objects[outputs[0]]=[str((cwd/a).resolve()) for a in args if a.endswith('.o')]
linked_objects={obj:objects[obj] for rows in archive_objects.values() for obj in rows}
(out/'compiled-scope-audit.json').write_text(json.dumps(dict(archives=archive_objects,objects=linked_objects,library_hashes=libs),indent=2)+'\n')
e['binary_sha256']=sha(out/'baseline');e['configuration']=dict(rooms=1000,hot_rooms=0,maxRooms=1024,coordinator_maxInflight=16,manual_tick_period_ms=50,warmup_seconds=45,measurement_denominator_if_reached=40000,real_monotonic_clock=True,physical_wals=3,perf_hz=99,perf_seconds=8,callgraph='frame-pointer',gdb=False)
stop=threading.Event();clock_rows=[]
def clocks():
 with (out/'raw-clocks.csv').open('w',newline='') as f:
  w=csv.writer(f);w.writerow(['realtime_ns','monotonic_ns','monotonic_raw_ns','rt_minus_mono_ns','mono_minus_raw_ns'])
  while not stop.is_set():
   rt=time.clock_gettime_ns(time.CLOCK_REALTIME);mo=time.clock_gettime_ns(time.CLOCK_MONOTONIC);raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
   row=[rt,mo,raw,rt-mo,mo-raw];clock_rows.append(row);w.writerow(row);f.flush();stop.wait(.01)
clock_thread=threading.Thread(target=clocks,daemon=True);clock_thread.start()
def task_cpu(pid):
 rows={}
 for p in Path('/proc/'+str(pid)+'/task').glob('*/stat'):
  try:
   raw=p.read_text();end=raw.rfind(')');fields=raw[end+2:].split()
   rows[p.parent.name]=dict(name=raw[raw.find('(')+1:end],user_ticks=int(fields[11]),system_ticks=int(fields[12]))
  except (FileNotFoundError,ProcessLookupError):pass
 return rows
process=None;rc=None
try:
 with (out/'run.log').open('w') as log:
  process=subprocess.Popen([str(out/'baseline'),str(out)],stdout=log,stderr=subprocess.STDOUT,cwd=root,start_new_session=True);e['native_pid']=process.pid;native_started=time.monotonic();save()
  print(json.dumps({'stage':'native fixture live','pid':process.pid,'directory':str(out)}),flush=True)
  until=time.monotonic()+140
  while process.poll() is None and time.monotonic()<until:
   if 'BOOTSTRAP_COMPLETE' in (out/'run.log').read_text():break
   time.sleep(.05)
  if process.poll() is None and 'BOOTSTRAP_COMPLETE' in (out/'run.log').read_text():
   e['perf_started_monotonic_ns']=time.monotonic_ns();e['task_cpu_before']=task_cpu(process.pid);e['clock_ticks_per_second']=os.sysconf('SC_CLK_TCK');save()
   command('perf-record',['/usr/local/bin/perf','record','-F','99','--call-graph','fp','-p',str(process.pid),'-o',str(out/'perf.data'),'--','sleep','8'],timeout=20)
   e['perf_finished_monotonic_ns']=time.monotonic_ns();e['task_cpu_after']=task_cpu(process.pid)
  else:e['perf_not_started']='No bootstrap-complete while live before external guard'
  # External process guard remains original240s. It never extends native45s warmup.
  elapsed=time.monotonic()-native_started
  try:rc=process.wait(timeout=max(1,240-elapsed))
  except subprocess.TimeoutExpired:
   e['forced_termination']=True;os.killpg(process.pid,signal.SIGTERM)
   try:process.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait()
   rc=124
finally:
 stop.set();clock_thread.join(timeout=3)
e['exit_code']=rc;e['clock_samples']=len(clock_rows)
e['max_abs_realtime_minus_mono_step_ns']=max((abs(b[3]-a[3]) for a,b in zip(clock_rows,clock_rows[1:])),default=0)
e['max_abs_mono_minus_raw_step_ns']=max((abs(b[4]-a[4]) for a,b in zip(clock_rows,clock_rows[1:])),default=0)
if (out/'perf.data').exists() and (out/'perf.data').stat().st_size:
 command('perf-report',['/usr/local/bin/perf','report','--stdio','--no-children','--sort','symbol','--percent-limit','0.5','-i',str(out/'perf.data')],timeout=30)
 command('perf-script',['/usr/local/bin/perf','script','-i',str(out/'perf.data')],timeout=30)
text=(out/'run.log').read_text();e['summary_lines']=[line for line in text.splitlines() if line.startswith(('PROCESS ','RESULT ','BOOTSTRAP_COMPLETE','WARMUP ','ACTUAL_STATE ','DIAGNOSTIC_ERROR','MEASUREMENT ','[DEBUG-day35-profile]'))]
result={}
for line in e['summary_lines']:
 if line.startswith('RESULT '):
  for token in line.split()[1:]:
   k,v=token.split('=',1);result[k]=int(v) if v.isdigit() else v
e['result']=result;e['native_pid_gone']=process is not None and not Path('/proc/'+str(process.pid)).exists()
e['native_sources_unchanged']=all(sha(root/n)==h for n,h in checks.items());e['linked_library_hashes_after']={p:sha(p) for p in libs};e['linked_libraries_unchanged']=libs==e['linked_library_hashes_after'];e['parent_fd_after']=fd()
e['wal_artifacts']={str(p.relative_to(out)):dict(bytes=p.stat().st_size,sha256=sha(p)) for p in (out/'state').rglob('*') if p.is_file()};e['elapsed_seconds']=time.monotonic()-started
save();print(json.dumps({k:e[k] for k in ('run_dir','exit_code','result','native_pid_gone','native_sources_unchanged','linked_libraries_unchanged','clock_samples','max_abs_realtime_minus_mono_step_ns','max_abs_mono_minus_raw_step_ns')}),flush=True)
raise SystemExit(0 if result.get('closed')==1 and result.get('fd_before')==result.get('fd_after') and e['native_pid_gone'] else 1)

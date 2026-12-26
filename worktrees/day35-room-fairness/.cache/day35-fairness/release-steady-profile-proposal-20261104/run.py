from pathlib import Path
import os,sys,subprocess,json,time,hashlib,tarfile,io,shlex,threading,csv,signal,struct
if sys.argv[1:]!=['--run']:
 raise SystemExit('PREPARED ONLY. Run --run only after root releases the Release diagnostic CPU/source window.')
root=Path.cwd();prepared=Path(__file__).resolve().parent
base='4dea44f19aec45af86e4b544280e79e7a9aff2f9';build=root/'build-release'
prior=root/'.cache/day35-fairness/release4dea-resume-20261104-221122'
perf='/usr/local/bin/perf';sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
fd=lambda:len(list(Path('/proc/self/fd').iterdir()))
out=root/'.cache/day35-fairness'/('release4dea-unscored-steady-profile-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
e=dict(base_commit=base,run_dir=str(out),parent_pid=os.getpid(),stage='preflight',commands=[],performance_acceptance=False,p99_canonical_ack_ms=None,diagnostic_only=True,scope='Release same1000 trusted joined manual Rooms, single IO, real Worker/Authority/loopback RPC/3 WAL. UNSCORED12s/240000due to permit8s sampling after all1000warm. Not Gateway/Auth/PG, original2s, formal10s/60s or hot100k SLO.',parent_fd_before=fd())
child=None;profiler=None;clock=None

def save(): (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def command(label,args,cwd=root,timeout=180,required=True):
 begin=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(args,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  print(json.dumps(dict(stage=label,pid=p.pid,directory=str(out))),flush=True)
  try:code=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=3)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   code=124
 row=dict(label=label,command=args,exit_code=code,elapsed_seconds=time.monotonic()-begin,pid_gone=not Path('/proc/'+str(p.pid)).exists())
 e['commands'].append(row);save();print(json.dumps(row),flush=True)
 if required and code:raise RuntimeError(label+' failed '+str(code)+'; no automatic retry/fallback')
 return code

def task_cpu(pid):
 result={}
 for p in Path('/proc/'+str(pid)+'/task').glob('*/stat'):
  try:
   text=p.read_text();end=text.rfind(')');f=text[end+2:].split()
   result[p.parent.name]=dict(name=text[text.find('(')+1:end],user_ticks=int(f[11]),system_ticks=int(f[12]))
  except (FileNotFoundError,ProcessLookupError):pass
 return result

class Clocks:
 def __init__(self):self.stop=threading.Event();self.rows=[]
 def start(self):
  def loop():
   with (out/'raw-clocks.csv').open('w',newline='') as file:
    writer=csv.writer(file);writer.writerow(['realtime_ns','monotonic_ns','monotonic_raw_ns','rt_minus_mono_ns','mono_minus_raw_ns'])
    while not self.stop.is_set():
     rt=time.clock_gettime_ns(time.CLOCK_REALTIME);mono=time.clock_gettime_ns(time.CLOCK_MONOTONIC);raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
     row=[rt,mono,raw,rt-mono,mono-raw];self.rows.append(row);writer.writerow(row);file.flush();self.stop.wait(.01)
  self.thread=threading.Thread(target=loop,daemon=True);self.thread.start()
 def finish(self):
  self.stop.set();self.thread.join(timeout=3)
  return dict(samples=len(self.rows),max_abs_rt_minus_mono_step_ns=max((abs(b[3]-a[3]) for a,b in zip(self.rows,self.rows[1:])),default=0),max_abs_mono_minus_raw_step_ns=max((abs(b[4]-a[4]) for a,b in zip(self.rows,self.rows[1:])),default=0))

def verify_audit(audit):
 assert sha(build/'tests/lobby/arena_lobby_room_coordinator_tests')==audit['binary_sha256']
 byobj={}
 for row in json.loads((build/'compile_commands.json').read_text()):
  args=shlex.split(row['command'])
  if '-o' in args:byobj[str((Path(row['directory'])/args[args.index('-o')+1]).resolve())]=row['command']
 for row in audit['translation_units']:
  assert sha(row['source'])==row['source_sha256'] and sha(row['object'])==row['object_sha256'],row['object']
  assert sha(row['dependency_file'])==row['dependency_sha256'],row['dependency_file']
  assert byobj[row['object']]==row['command'],row['source']
  args=shlex.split(row['command']);assert '-O3' in args and '-DNDEBUG' in args and not any('-fsanitize' in x for x in args)
 assert all(sha(p)==h for p,h in audit['headers'].items())
 assert all(sha(p)==h for p,h in audit['libraries'].items())

try:
 save();assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base,'HEAD changed; refuse automatic repin'
 plan=json.loads((prepared/'plan.json').read_text());assert plan['base_commit']==base and plan['tool_route_supported']
 assert sha(prepared/'native-release-profile.cpp')==plan['prepared_helper_sha256']
 e['prepared_plan_sha256']=sha(prepared/'plan.json');e['git_status_before']=subprocess.check_output(['git','status','--short'],text=True)
 archive=subprocess.check_output(['git','archive',base]);(out/'source.tar').write_bytes(archive);e['source_archive_sha256']=hashlib.sha256(archive).hexdigest()
 files={};symlinks={}
 with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
  for member in tar.getmembers():
   if member.isfile():
    data=tar.extractfile(member).read();assert (root/member.name).read_bytes()==data,'Tracked file differs: '+member.name
    files[member.name]=hashlib.sha256(data).hexdigest()
   elif member.issym():assert os.readlink(root/member.name)==member.linkname;symlinks[member.name]=member.linkname
 e['full_archive_file_hashes_before']=files;e['archive_symlinks']=symlinks
 untracked=subprocess.check_output(['git','ls-files','--others','--exclude-standard'],text=True).splitlines()
 e['untracked_native_inputs']=[p for p in untracked if Path(p).parts[0] in ('shared','services','domain','tests','cmake') and (Path(p).suffix in ('.h','.hpp','.cpp','.c','.cc','.proto','.cmake') or Path(p).name=='CMakeLists.txt')]
 assert not e['untracked_native_inputs'],'Untracked native build inputs require explicit review'
 for k,v in os.environ.items():
  if k=='LD_PRELOAD' or k.startswith(('ARENA_TEST_CLOCK','ARENA_CLOCK_')):assert not v,'Raw clock environment changed: '+k
 config={}
 for line in (build/'CMakeCache.txt').read_text().splitlines():
  if line.startswith(('#','//')) or ':' not in line or '=' not in line:continue
  key,value=line.split(':',1);_,value=value.split('=',1);config[key]=value
 assert config['CMAKE_BUILD_TYPE']=='Release' and config['ARENA_ENABLE_UBSAN'].upper() in ('OFF','FALSE','0','NO','N','')
 assert config['ARENA_ENABLE_RPC_TESTS']=='ON' and config['ARENA_ENABLE_POSTGRES_TESTS']=='ON'
 for k in ('ARENA_POSTGRES_BIN','ARENA_POSTGRES_SHARE','ARENA_POSTGRES_TEST_PYTHON','ARENA_RUNTIME_TEST_PYTHON','FETCHCONTENT_SOURCE_DIR_GOOGLETEST'):assert Path(config[k]).exists(),k
 e['verified_release_configuration']={k:config[k] for k in ('CMAKE_BUILD_TYPE','CMAKE_CXX_COMPILER','CMAKE_CXX_FLAGS','CMAKE_CXX_FLAGS_RELEASE','ARENA_ENABLE_UBSAN','ARENA_ENABLE_RPC_TESTS','ARENA_ENABLE_POSTGRES_TESTS','ARENA_POSTGRES_BIN','ARENA_POSTGRES_SHARE','ARENA_POSTGRES_TEST_PYTHON','ARENA_RUNTIME_TEST_PYTHON','FETCHCONTENT_SOURCE_DIR_GOOGLETEST')}
 command('ordinary-release-build',['cmake','--build','build-release','--target','arena_lobby_room_coordinator_tests','-j2'],timeout=1800)
 audit=json.loads((prior/'compiled-scope-audit.json').read_text());verify_audit(audit)
 (out/'compiled-scope-audit.json').write_text(json.dumps(audit,indent=2)+'\n')
 e['reused_exact_actual_release_build_audit']=str(prior/'compiled-scope-audit.json');e['verified_tu_count']=len(audit['translation_units']);e['verified_dependency_headers']=len(audit['headers']);e['verified_libraries']=audit['libraries'];e['compile_database_sha256_before']=sha(build/'compile_commands.json')
 linkfile=build/'tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt';where=linkfile.parents[2];link=shlex.split(linkfile.read_text());assert link==audit['link_command'];e['release_link_file_sha256']=sha(linkfile)
 flags={}
 flagfile=linkfile.parent/'flags.make'
 for line in flagfile.read_text().splitlines():
  if ' = ' in line:key,value=line.split(' = ',1);flags[key]=shlex.split(value)
 prior_e=json.loads((prior/'evidence.json').read_text());assert flags==prior_e['harness_release_flags'];e['helper_release_flags']=flags;e['flags_file_sha256']=sha(flagfile)
 source=out/'native-release-profile.cpp';source.write_bytes((prepared/'native-release-profile.cpp').read_bytes());e['harness_sha256']=sha(source)
 compiler=['/usr/bin/g++-15']+flags['CXX_DEFINES']+flags['CXX_INCLUDES']+flags['CXX_FLAGS']+['-c',str(source),'-o',str(out/'profile.o')]
 helperlink=link[:];helperlink[helperlink.index('CMakeFiles/arena_lobby_room_coordinator_tests.dir/RoomCoordinatorTest.cpp.o')]=str(out/'profile.o');helperlink[helperlink.index('-o')+1]=str(out/'profile');helperlink=[arg for arg in helperlink if 'libgtest_main.a' not in arg]
 command('compile-helper',compiler);command('link-helper',helperlink,cwd=where)
 e['harness_object_sha256']=sha(out/'profile.o');e['diagnostic_binary_sha256']=sha(out/'profile');e['helper_link_command']=helperlink
 command('perf-build-options',[perf,'version','--build-options']);command('perf-record-help',[perf,'record','-h'],required=False)
 helptext=(out/'perf-record-help.log').read_text();assert all(x in helptext for x in ('--no-buildid','--no-buildid-cache','dwarf|lbr','8192'))
 assert 'dwarf-unwind: [ on  ]' in (out/'perf-build-options.log').read_text()
 command('release-elf-sections',['readelf','-SW',str(out/'profile')]);sectiontext=(out/'release-elf-sections.log').read_text();assert all(x in sectiontext for x in ('.eh_frame','.eh_frame_hdr','.symtab')) and '.debug_info' not in sectiontext
 e['component_configuration']=plan['configuration'];e['perf_configuration']=plan['perf'];e['stage']='live fixture';save()
 clock=Clocks();clock.start()
 with (out/'run.log').open('w') as log:
  child=subprocess.Popen([str(out/'profile'),str(out)],cwd=root,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);native_start=time.monotonic();native_deadline=native_start+240;e['native_pid']=child.pid;e['native_started_monotonic_ns']=time.monotonic_ns();save()
  print(json.dumps(dict(stage='UNSCORED Release fixture live; waiting for actual1000-room warmup',pid=child.pid,directory=str(out),external_guard_seconds=240)),flush=True)
  while child.poll() is None and time.monotonic()<native_deadline:
   text=(out/'run.log').read_text()
   if 'UNSCORED_PROFILE_BEGIN ' in text:break
   time.sleep(.01)
  text=(out/'run.log').read_text();warm=any(s.startswith('WARMUP ') for s in text.splitlines());begin=any(s.startswith('UNSCORED_PROFILE_BEGIN ') for s in text.splitlines())
  e['warmup_passed']=warm;e['unscored_profile_started']=begin
  if warm and begin and child.poll() is None:
   args=[perf,'record','--no-buildid','--no-buildid-cache','-e','cpu-clock:u','-F','49','--call-graph','dwarf,8192','-p',str(child.pid),'-o',str(out/'perf.data')]
   with (out/'perf-record.log').open('w') as recordlog:
    e['task_cpu_before']=task_cpu(child.pid);e['clock_ticks_per_second']=os.sysconf('SC_CLK_TCK');e['perf_sample_requested_start_ns']=time.monotonic_ns();sample_start=time.monotonic()
    profiler=subprocess.Popen(args,stdout=recordlog,stderr=subprocess.STDOUT,start_new_session=True);e['perf_pid']=profiler.pid;e['perf_record_command']=args;save()
    print(json.dumps(dict(stage='UNSCORED8s perf live after all1000warm',native_pid=child.pid,perf_pid=profiler.pid,directory=str(out))),flush=True)
    end=sample_start+8
    while profiler.poll() is None and time.monotonic()<end:time.sleep(min(.02,max(0,end-time.monotonic())))
    e['perf_sample_stop_requested_ns']=time.monotonic_ns();e['task_cpu_after']=task_cpu(child.pid)
    e['perf_total_guard_seconds']=60;e['perf_sample_request_elapsed_seconds']=time.monotonic()-sample_start
    if profiler.poll() is None:
     profiler.send_signal(signal.SIGINT);e['perf_graceful_sigint_sent']=True;finalize=time.monotonic()
     try:perf_rc=profiler.wait(timeout=max(1,60-(time.monotonic()-sample_start)))
     except subprocess.TimeoutExpired:
      # Preserve the failed raw file; never salvage/replay it as a successful record.
      e['perf_total_exceeded_60s']=True;e['perf_forced_kill']=True;profiler.kill();profiler.wait();perf_rc=124
     e['perf_finalize_seconds']=time.monotonic()-finalize
    else:perf_rc=profiler.returncode;e['perf_ended_before_requested_stop']=True
    e['perf_exit_code']=perf_rc;e['perf_pid_gone']=not Path('/proc/'+str(profiler.pid)).exists();save()
    print(json.dumps(dict(stage='perf terminal',exit_code=perf_rc,finalize_seconds=e.get('perf_finalize_seconds'),directory=str(out))),flush=True)
  else:e['perf_not_started']='No complete real1000warm marker while native process live; do not change45s gate or retry'
  try:native_rc=child.wait(timeout=max(1,native_deadline-time.monotonic()))
  except subprocess.TimeoutExpired:
   e['native_forced_termination']=True;os.killpg(child.pid,signal.SIGTERM)
   try:child.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
   native_rc=124
 e['native_exit_code']=native_rc;e['native_pid_gone']=not Path('/proc/'+str(child.pid)).exists();e['raw_clock']=clock.finish();clock=None
 text=(out/'run.log').read_text();e['summary_lines']=[s for s in text.splitlines() if s.startswith(('PROCESS ','BOOTSTRAP_COMPLETE','WARMUP ','UNSCORED_PROFILE','UNSCORED_RESULT','ACTUAL_STATE ','DIAGNOSTIC_ERROR','PROFILER_PERMISSION_FAILED'))]
 result={}
 for line in e['summary_lines']:
  if line.startswith('UNSCORED_RESULT '):
   for token in line.split()[1:]:
    key,value=token.split('=',1);result[key]=int(value) if value.isdigit() else value
 e['unscored_component_result']=result;e['all_due_included_in_unscored_denominator']=result.get('expected_due')==240000
 e['native_physical_close_ok']=result.get('closed')==1 and result.get('fd_before')==result.get('fd_after') and e['native_pid_gone'] and not e.get('native_forced_termination')
 if e['native_physical_close_ok']:
  command('offline-wal-audit',['python3',str(root/'.cache/day35-fairness/audit-component-wal.py'),str(out)],timeout=45)
  e['epoch_churn']=json.loads((out/'offline-wal-summary.json').read_text())
 path=out/'perf.data';e['perf_data_finalized']=False
 if path.is_file():
  e['perf_data_bytes']=path.stat().st_size;e['perf_data_sha256']=sha(path)
  with path.open('rb') as file:header=file.read(104)
  if len(header)>=104 and header[:8]==b'PERFILE2':
   offset,size=struct.unpack_from('<QQ',header,40);e['perf_header_data_offset']=offset;e['perf_header_data_size']=size
   e['perf_data_finalized']=size>0 and offset+size<=path.stat().st_size
 if e.get('perf_exit_code')==0 and e['perf_data_finalized']:
  e['perf_report_exit_code']=command('perf-report-leaf',[perf,'report','--stdio','--no-children','--sort','comm,pid,tid,symbol','--percent-limit','0.5','-i',str(path)],timeout=60,required=False)
  e['perf_script_exit_code']=command('perf-script',[perf,'script','--ns','--show-lost-events','-F','+period','-i',str(path)],timeout=60,required=False)
 else:e['perf_decode_skipped']='Record failed or header unfinalized; original file preserved, no salvage/retry'
 e['profile_artifacts_complete']=e.get('perf_script_exit_code')==0 and e.get('perf_report_exit_code')==0 and e['perf_data_finalized'] and not e.get('perf_ended_before_requested_stop')
 e['interpretation_boundary']='Profile is UNSCORED and sampled function CPU attribution only. Missing/unknown/8KiB-truncated and inlined stacks must be quantified; inclusive sets overlap; no Debug% transfer, no P99 from snapshot polling, no exact per-tick phase timings without phase observer.'
 verify_audit(audit);e['source_archive_files_unchanged']=all(sha(root/p)==h for p,h in files.items()) and all(os.readlink(root/p)==v for p,v in symlinks.items());e['release_closure_unchanged']=True
 e['compile_database_unchanged']=sha(build/'compile_commands.json')==e['compile_database_sha256_before'];e['helper_object_unchanged']=sha(out/'profile.o')==e['harness_object_sha256'];e['helper_binary_unchanged']=sha(out/'profile')==e['diagnostic_binary_sha256']
 e['git_status_after']=subprocess.check_output(['git','status','--short'],text=True);e['parent_fd_after']=fd();e['stage']='terminal; no automatic rerun';save()
 print(json.dumps({k:e.get(k) for k in ('run_dir','stage','warmup_passed','native_exit_code','unscored_component_result','native_physical_close_ok','perf_exit_code','perf_data_finalized','profile_artifacts_complete','raw_clock','source_archive_files_unchanged','release_closure_unchanged','helper_binary_unchanged')}),flush=True)
 raise SystemExit(0 if e['native_physical_close_ok'] and e['profile_artifacts_complete'] and e['source_archive_files_unchanged'] and e['compile_database_unchanged'] else 1)
except BaseException as ex:
 if not isinstance(ex,SystemExit):e['stage']='failed; no automatic rerun';e['error']=repr(ex);save();print(json.dumps(dict(directory=str(out),stage=e['stage'],error=repr(ex))),flush=True)
 raise
finally:
 if profiler is not None and profiler.poll() is None:
  profiler.send_signal(signal.SIGINT)
  try:profiler.wait(timeout=60)
  except subprocess.TimeoutExpired:profiler.kill();profiler.wait();e['perf_cleanup_forced_kill']=True
 if child is not None and child.poll() is None:
  # Exceptional observer failure must not strand fixture processes. Normal native path closes all3WAL first.
  try:child.wait(timeout=max(1,native_deadline-time.monotonic()))
  except subprocess.TimeoutExpired:
   e['native_cleanup_forced_termination']=True;os.killpg(child.pid,signal.SIGTERM)
   try:child.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
 if clock is not None:e['raw_clock_exceptional_cleanup']=clock.finish()
 e['all_owned_children_terminal']=(child is None or child.poll() is not None) and (profiler is None or profiler.poll() is not None);save()
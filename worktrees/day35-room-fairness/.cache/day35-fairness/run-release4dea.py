from pathlib import Path
import os,sys,subprocess,json,time,hashlib,tarfile,io,shlex,xml.etree.ElementTree as ET,collections,threading,csv,signal,re
root=Path.cwd();base='4dea44f19aec45af86e4b544280e79e7a9aff2f9';build=root/'build-release'
out=root/'.cache/day35-fairness'/('release4dea-resume-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base
e=dict(base_commit=base,run_dir=str(out),scope='gcc15-release preset production-configuration component diagnosis. First exact19 existing Coordinator cases, then once same single-IO1000-room45s/2s probe only if19pass; not60s/hot100k/P99 acceptance.',performance_acceptance=False,p99_canonical_ack_ms=None,commands=[],stage='preflight')
checks={}
with tarfile.open(fileobj=io.BytesIO(subprocess.check_output(['git','archive',base,'shared','services','domain','CMakeLists.txt','CMakePresets.json']))) as tar:
 for m in tar.getmembers():
  if not m.isfile():continue
  p=Path(m.name)
  if p.suffix not in ('.cpp','.cc','.c','.h','.hpp','.proto') and p.name not in ('CMakeLists.txt','CMakePresets.json'):continue
  data=tar.extractfile(m).read();assert (root/m.name).read_bytes()==data,m.name;checks[m.name]=hashlib.sha256(data).hexdigest()
e['source_archive_hashes']=checks
def readcache(path):
 d={}
 for line in path.read_text().splitlines():
  if line.startswith(('#','//')) or ':' not in line or '=' not in line:continue
  name,rest=line.split(':',1);typ,value=rest.split('=',1);d[name]=(typ,value)
 return d
normal=readcache(root/'build/CMakeCache.txt')
inherit={k:v for k,v in normal.items() if k.startswith('ARENA_') and k!='ARENA_ENABLE_UBSAN' and v[0]!='INTERNAL'}
for k in ('ARENA_ENABLE_RPC_TESTS','ARENA_ENABLE_POSTGRES_TESTS'):assert inherit[k][1]=='ON'
for k in ('ARENA_POSTGRES_BIN','ARENA_POSTGRES_SHARE','ARENA_POSTGRES_TEST_PYTHON','ARENA_RUNTIME_TEST_PYTHON'):assert Path(inherit[k][1]).exists(),k
gtest=normal['FETCHCONTENT_SOURCE_DIR_GOOGLETEST'][1];assert Path(gtest).is_dir()
inherit['FETCHCONTENT_SOURCE_DIR_GOOGLETEST']=('PATH',gtest);inherit['FETCHCONTENT_FULLY_DISCONNECTED']=('BOOL','ON')
for key in ('Python3','Python'):
 value=normal.get(key+'_EXECUTABLE',normal.get('_'+key+'_EXECUTABLE'))
 if value and Path(value[1]).is_file():inherit[key+'_EXECUTABLE']=('FILEPATH',value[1])
e['inherited_verified_normal_configuration']={k:dict(type=v[0],value=v[1]) for k,v in inherit.items()}
def save(): (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def run(label,args,cwd=root,timeout=180):
 started=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(args,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  print(json.dumps({'stage':label,'pid':p.pid,'directory':str(out)}),flush=True)
  try:rc=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
 row=dict(label=label,command=args,exit_code=rc,elapsed_seconds=time.monotonic()-started,pid_gone=not Path('/proc/'+str(p.pid)).exists());e['commands'].append(row);save();print(json.dumps(row),flush=True)
 if rc:raise RuntimeError(label+' failed '+str(rc))
 return rc
class Clocks:
 def __init__(self,name):self.stop=threading.Event();self.rows=[];self.path=out/name
 def start(self):
  def loop():
   with self.path.open('w',newline='') as f:
    w=csv.writer(f);w.writerow(['realtime_ns','monotonic_ns','monotonic_raw_ns','rt_minus_mono_ns','mono_minus_raw_ns'])
    while not self.stop.is_set():
     r=time.clock_gettime_ns(time.CLOCK_REALTIME);m=time.clock_gettime_ns(time.CLOCK_MONOTONIC);raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW);row=[r,m,raw,r-m,m-raw];self.rows.append(row);w.writerow(row);f.flush();self.stop.wait(.01)
  self.thread=threading.Thread(target=loop,daemon=True);self.thread.start()
 def finish(self):
  self.stop.set();self.thread.join(timeout=3)
  return dict(samples=len(self.rows),max_abs_rt_minus_mono_step_ns=max((abs(b[3]-a[3]) for a,b in zip(self.rows,self.rows[1:])),default=0),max_abs_mono_minus_raw_step_ns=max((abs(b[4]-a[4]) for a,b in zip(self.rows,self.rows[1:])),default=0))
try:
 save()
 configure=['cmake','--preset','gcc15-release']+[f'-D{k}:{typ}={value}' for k,(typ,value) in inherit.items()]
 e['configured_cache_reused_without_reconfigure']=str(root/'.cache/day35-fairness/release4dea-20261104-220925/evidence.json')
 assert (build/'CMakeCache.txt').is_file()
 save()
 cfg=readcache(build/'CMakeCache.txt')
 assert cfg['CMAKE_BUILD_TYPE'][1]=='Release' and cfg['ARENA_ENABLE_UBSAN'][1].upper() in ('OFF','FALSE','0','NO','N','')
 for k in ('ARENA_ENABLE_RPC_TESTS','ARENA_ENABLE_POSTGRES_TESTS'):assert cfg[k][1]=='ON'
 assert not any('-fsanitize' in cfg.get(k,('',''))[1] for k in ('CMAKE_CXX_FLAGS','CMAKE_EXE_LINKER_FLAGS'))
 e['verified_release_configuration']={k:cfg[k] for k in ['CMAKE_BUILD_TYPE','ARENA_ENABLE_UBSAN','CMAKE_CXX_COMPILER','CMAKE_CXX_FLAGS','CMAKE_CXX_FLAGS_RELEASE','CMAKE_EXE_LINKER_FLAGS','ARENA_ENABLE_RPC_TESTS','ARENA_ENABLE_POSTGRES_TESTS','FETCHCONTENT_SOURCE_DIR_GOOGLETEST']};save()
 run('build',['cmake','--build','build-release','--target','arena_lobby_room_coordinator_tests','-j2'],timeout=1800)
 # Audit every actually linked object and its headers, not the unbuilt compile database.
 target=build/'tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt';link=shlex.split(target.read_text());where=target.parents[2]
 libs={str((where/a).resolve()):sha((where/a).resolve()) for a in link if a.endswith(('.a','.so')) and (where/a).is_file()}
 objects={str((where/a).resolve()) for a in link if a.endswith('.o')}
 for lp in build.rglob('link.txt'):
  args=shlex.split(lp.read_text());cwd=lp.parents[2]
  if args and Path(args[0]).name in ('ar','gcc-ar','gcc-ar-15'):
   archives=[str((cwd/a).resolve()) for a in args if a.endswith('.a')]
   if archives and archives[0] in libs:objects.update(str((cwd/a).resolve()) for a in args if a.endswith('.o'))
 byobj={}
 for c in json.loads((build/'compile_commands.json').read_text()):
  args=shlex.split(c['command'])
  if '-o' in args:byobj[str((Path(c['directory'])/args[args.index('-o')+1]).resolve())]=(c,args)
 tus=[];headers={}
 for obj in sorted(objects):
  c,args=byobj[obj];assert '-O3' in args and '-DNDEBUG' in args and not any('-fsanitize' in a for a in args),(obj,args)
  assert Path(obj).is_relative_to(build)
  dep=Path(obj+'.d');assert dep.is_file(),str(dep)
  dependencies=shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1])
  for f in dependencies:
   p=Path(f)
   if p.is_file() and p.suffix not in ('.cpp','.cc','.c'):headers[str(p.resolve())]=sha(p)
  tus.append(dict(source=c['file'],source_sha256=sha(c['file']),object=obj,object_sha256=sha(obj),dependency_file=str(dep),dependency_sha256=sha(dep),command=c['command']))
 binary=build/'tests/lobby/arena_lobby_room_coordinator_tests'
 audit=dict(scope='All actually linked Release project/GTest/generated TUs and dependency headers; system.so flags external/unasserted',translation_units=tus,headers=headers,libraries=libs,link_command=link,binary_sha256=sha(binary))
 (out/'compiled-scope-audit.json').write_text(json.dumps(audit,indent=2)+'\n')
 e['release_linked_tus']=len(tus);e['release_header_count']=len(headers);e['release_test_binary_sha256']=sha(binary);e['release_libraries_before']=libs;save()
 inv=subprocess.run(['ctest','--test-dir','build-release','--show-only=json-v1'],capture_output=True,text=True,check=True)
 (out/'ctest-inventory.json').write_text(inv.stdout);inventory=json.loads(inv.stdout)
 selected=[t['name'] for t in inventory['tests'] if t.get('command') and t['command'][0]==str(binary)]
 assert len(selected)==19 and len(set(selected))==19,selected
 normalinv=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True))
 expected=[t['name'] for t in normalinv['tests'] if t.get('command') and t['command'][0]==str(root/'build/tests/lobby/arena_lobby_room_coordinator_tests')]
 assert set(selected)==set(expected) and len(expected)==19
 e['expected_release_tests']=selected;e['registered_case_identity_matches_normal19']=True;save()
 clock=Clocks('test-raw-clocks.csv');clock.start()
 try:run('ctest',['ctest','--test-dir','build-release','--output-on-failure','--no-tests=error','--stop-on-failure','--parallel','1','--output-junit',str(out/'junit.xml'),'-R','^('+'|'.join(re.escape(s) for s in selected)+')$'],timeout=180)
 finally:e['test_raw_clock']=clock.finish();save()
 tests=ET.parse(out/'junit.xml').getroot().findall('.//testcase')
 assert len(tests)==19 and collections.Counter(t.attrib['name'] for t in tests)==collections.Counter(selected)
 assert all(t.find('failure') is None and t.find('error') is None and t.find('skipped') is None for t in tests)
 assert sha(binary)==audit['binary_sha256'] and all(sha(p)==h for p,h in libs.items())
 assert all(sha(root/n)==h for n,h in checks.items())
 e['release_cases_passed']=19;e['release_case_artifacts_stable']=True;save()
 print(json.dumps({'stage':'all19 Release cases passed; preparing single original1000 component','directory':str(out)}),flush=True)
 # Same source bytes and limits as the earlier component; Release compiler/link flags only differ.
 source=out/'native-baseline.cpp';source.write_bytes((root/'.cache/day35-fairness/current-native-baseline-20261104-201532/native-baseline.cpp').read_bytes());e['harness_sha256']=sha(source)
 opts={}
 for line in (build/'tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/flags.make').read_text().splitlines():
  if ' = ' in line:k,v=line.split(' = ',1);opts[k]=shlex.split(v)
 assert '-O3' in opts['CXX_FLAGS'] and '-DNDEBUG' in opts['CXX_FLAGS'] and not any('-fsanitize' in x for x in opts['CXX_FLAGS'])
 e['harness_release_flags']=opts
 compile=['/usr/bin/g++-15']+opts['CXX_DEFINES']+opts['CXX_INCLUDES']+opts['CXX_FLAGS']+['-c',str(source),'-o',str(out/'baseline.o')]
 hlink=link[:];hlink[hlink.index('CMakeFiles/arena_lobby_room_coordinator_tests.dir/RoomCoordinatorTest.cpp.o')]=str(out/'baseline.o');hlink[hlink.index('-o')+1]=str(out/'baseline');hlink=[a for a in hlink if 'libgtest_main.a' not in a]
 run('compile-helper',compile);run('link-helper',hlink,cwd=where)
 e['harness_object_sha256']=sha(out/'baseline.o');e['diagnostic_binary_sha256']=sha(out/'baseline');e['component_configuration']=dict(rooms=1000,hot_rooms=0,io_threads=1,coordinator_maxInflight=16,autoTicks=False,warmup_seconds=45,measurement_seconds=2,expected_due_if_measured=40000,physical_wals=3,raw_clock=True)
 for k,v in os.environ.items():
  if k=='LD_PRELOAD' or k.startswith(('ARENA_TEST_CLOCK','ARENA_CLOCK_')):assert not v,'raw env not clean '+k
 e['parent_fd_before_native']=len(list(Path('/proc/self/fd').iterdir()));save()
 clock=Clocks('raw-clocks.csv');clock.start();child=None
 try:
  with (out/'run.log').open('w') as log:
   child=subprocess.Popen([str(out/'baseline'),str(out)],stdout=log,stderr=subprocess.STDOUT,start_new_session=True);e['native_pid']=child.pid;save();print(json.dumps({'stage':'Release component live','pid':child.pid,'directory':str(out)}),flush=True)
   try:rc=child.wait(timeout=240)
   except subprocess.TimeoutExpired:
    e['forced_termination']=True;os.killpg(child.pid,signal.SIGTERM)
    try:child.wait(timeout=10)
    except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
    rc=124
 finally:
  e['native_raw_clock']=clock.finish()
  if child and child.poll() is None:os.killpg(child.pid,signal.SIGKILL);child.wait();e['forced_termination']=True
 e['native_exit_code']=rc;e['native_pid_gone']=not Path('/proc/'+str(child.pid)).exists()
 e['component_summary_lines']=[s for s in (out/'run.log').read_text().splitlines() if s.startswith(('PROCESS ','BOOTSTRAP_COMPLETE','WARMUP ','ACTUAL_STATE ','MEASUREMENT ','RESULT ','DIAGNOSTIC_ERROR'))]
 result={}
 for line in e['component_summary_lines']:
  if line.startswith('RESULT '):
   for t in line.split()[1:]:
    k,v=t.split('=',1);result[k]=int(v) if v.isdigit() else v
 e['component_result']=result;e['component_warmup_passed']=any(s.startswith('WARMUP ') for s in e['component_summary_lines']);e['component_measurement_started']=bool(result.get('ran'))
 e['parent_fd_after_native']=len(list(Path('/proc/self/fd').iterdir()))
 if result.get('closed')==1:run('offline-wal-audit',['python3',str(root/'.cache/day35-fairness/audit-component-wal.py'),str(out)],timeout=45);e['epoch_churn']=json.loads((out/'offline-wal-summary.json').read_text())
 e['sources_unchanged']=all(sha(root/n)==h for n,h in checks.items());e['libraries_unchanged']=all(sha(p)==h for p,h in libs.items());e['release_binary_unchanged']=sha(binary)==audit['binary_sha256']
 e['stage']='Release19passed; component diagnostic terminal';save()
 print(json.dumps({k:e.get(k) for k in ('run_dir','release_cases_passed','release_linked_tus','release_header_count','component_warmup_passed','component_measurement_started','component_result','native_pid_gone','native_raw_clock','sources_unchanged','libraries_unchanged','release_binary_unchanged')}),flush=True)
 sys.exit(0 if result.get('closed')==1 and result.get('fd_before')==result.get('fd_after') and not e.get('forced_termination') and e['native_pid_gone'] and e['sources_unchanged'] and e['libraries_unchanged'] else 1)
except BaseException as ex:
 if isinstance(ex,SystemExit):raise
 e['stage']='failed; subsequent diagnostic stopped';e['error']=repr(ex);save();print(json.dumps({'directory':str(out),'stage':e['stage'],'error':repr(ex)}),flush=True);raise

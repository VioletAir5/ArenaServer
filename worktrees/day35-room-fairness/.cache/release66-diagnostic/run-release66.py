from pathlib import Path
import os,sys,subprocess,json,time,hashlib,tarfile,io,shlex,xml.etree.ElementTree as ET,threading,csv,re,resource,shutil,argparse
root=Path(__file__).resolve().parents[2];cache=Path(__file__).resolve().parent
BASE='66a26858dd4a14df23fe5bf37a4d9c17e14be28a'
parser=argparse.ArgumentParser();parser.add_argument('stage',choices=['build','sanity','diagnose']);parser.add_argument('--out');args=parser.parse_args()
out=Path(args.out).resolve() if args.out else cache/('release66-'+time.strftime('%Y%m%d-%H%M%S'))
assert out.is_relative_to(cache) and out!=cache
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def shell(cmd,cwd=root):return subprocess.check_output(cmd,cwd=cwd,text=True)
def source_gate():
 assert shell(['git','rev-parse','HEAD']).strip()==BASE
 changes=shell(['git','status','--porcelain=v1','--untracked-files=all']);assert not changes,changes
 result={}
 with tarfile.open(fileobj=io.BytesIO(subprocess.check_output(['git','archive',BASE,'shared','services','domain','tests','CMakeLists.txt','CMakePresets.json'],cwd=root))) as tar:
  for m in tar.getmembers():
   p=Path(m.name)
   if not m.isfile() or (p.suffix not in ('.cpp','.cc','.c','.h','.hpp','.proto','.cmake') and p.name not in ('CMakeLists.txt','CMakePresets.json')):continue
   data=tar.extractfile(m).read();assert (root/p).read_bytes()==data,m.name;result[m.name]=hashlib.sha256(data).hexdigest()
 for k,v in os.environ.items():
  if k=='LD_PRELOAD' or k.startswith(('ARENA_TEST_CLOCK','ARENA_CLOCK_')):assert not v,k
 assert not any('-fsanitize' in os.environ.get(k,'') for k in ['CXXFLAGS','CFLAGS','LDFLAGS'])
 return result
def readcache(path):
 d={}
 for line in path.read_text().splitlines():
  if line.startswith(('#','//')) or ':' not in line or '=' not in line:continue
  name,rest=line.split(':',1);typ,value=rest.split('=',1);d[name]=(typ,value)
 return d
def no_core():resource.setrlimit(resource.RLIMIT_CORE,(0,0))
if args.stage=='build':
 assert not out.exists();out.mkdir();assert shutil.disk_usage(root).free>8*1024**3
 e={'source_commit':BASE,'source_archive_hashes':source_gate(),'out':str(out),'commands':[],'scope':'Release single-IO1000normal manual40pulse2s diagnostic; no hot/canonical-ACK histogram/formal SLO','p99_ms':None,'performance_acceptance':False,'forced':False,'runner_sha':sha(__file__)}
else:
 e=json.loads((out/'evidence.json').read_text());assert e['runner_sha']==sha(__file__);assert e['source_archive_hashes']==source_gate()
build=out/'build';evidence=out/'evidence.json'
def save():evidence.write_text(json.dumps(e,indent=2)+'\n')
def run(label,command,cwd=root,allowed=(0,)):
 row={'label':label,'command':list(map(str,command)),'cwd':str(cwd)};start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(command,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,preexec_fn=no_core);row['pid']=p.pid;e['commands'].append(row);save();print(json.dumps({'stage':label,'pid':p.pid,'directory':str(out)}),flush=True);rc=p.wait()
 row.update(rc=rc,seconds=time.monotonic()-start,pid_gone=not Path('/proc',str(p.pid)).exists());save();print(json.dumps({'terminal':label,'rc':rc}),flush=True)
 assert rc in allowed,(label,rc);return rc
def link_args(target):
 p=build/'tests/lobby/CMakeFiles'/f'{target}.dir/link.txt';return shlex.split(p.read_text()),p.parents[2]
def closure(link,cwd):
 libs={str((cwd/v).resolve()):sha((cwd/v).resolve()) for v in link if (cwd/v).is_file() and ('.so' in Path(v).name or v.endswith('.a'))};objects={str((cwd/v).resolve()) for v in link if v.endswith('.o')};members={}
 for lp in build.rglob('link.txt'):
  cmd=shlex.split(lp.read_text().splitlines()[0]);where=lp.parents[2]
  if not cmd or Path(cmd[0]).name not in ['ar','gcc-ar','gcc-ar-15']:continue
  archives=[(where/v).resolve() for v in cmd if v.endswith('.a')]
  if not archives or str(archives[0]) not in libs:continue
  archive=archives[0];objs=[(where/v).resolve() for v in cmd if v.endswith('.o')];names=shell(['ar','t',str(archive)]).splitlines();assert names==[p.name for p in objs] and len(names)==len(set(names)),str(archive)
  checks=[]
  for obj in objs:
   assert obj.is_relative_to(build);blob=subprocess.check_output(['ar','p',str(archive),obj.name]);assert hashlib.sha256(blob).hexdigest()==sha(obj)
   checks.append({'member':obj.name,'object':str(obj),'sha':sha(obj)});objects.add(str(obj))
  members[str(archive)]=checks
 return libs,objects,members
def compile_audit(objects,log):
 table={}
 for entry in json.loads((build/'compile_commands.json').read_text()):
  words=shlex.split(entry['command']);obj=str((Path(entry['directory'])/words[words.index('-o')+1]).resolve());table[obj]=entry
 tus=[];deps={}
 for obj in sorted(objects):
  assert Path(obj).is_relative_to(build);entry=table[obj];words=shlex.split(entry['command']);assert '-O3' in words and '-DNDEBUG' in words and not any('-fsanitize' in v for v in words)
  actual=[l for l in log.splitlines() if '/usr/bin/g++-15 ' in l and '-c '+entry['file'] in l];assert actual,entry['file']
  dep=Path(obj+'.d');assert dep.is_file()
  for value in shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1]):
   p=Path(value);p=p if p.is_absolute() else Path(entry['directory'])/p
   if p.is_file():deps[str(p.resolve())]=sha(p)
  tus.append({'source':entry['file'],'source_sha':sha(entry['file']),'object':obj,'object_sha':sha(obj),'dependency_file':str(dep),'dependency_sha':sha(dep),'command':entry['command'],'actual_commands':actual})
 return tus,deps
class Clocks:
 def __init__(self,name):self.event=threading.Event();self.rows=[];self.path=out/name
 def start(self):
  def loop():
   with self.path.open('w',newline='') as f:
    w=csv.writer(f);w.writerow(['realtime_ns','monotonic_ns','monotonic_raw_ns','rt_minus_mono_ns','mono_minus_raw_ns'])
    while not self.event.is_set():
     r=time.clock_gettime_ns(time.CLOCK_REALTIME);m=time.clock_gettime_ns(time.CLOCK_MONOTONIC);raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW);row=[r,m,raw,r-m,m-raw];self.rows.append(row);w.writerow(row);f.flush();self.event.wait(.01)
  self.thread=threading.Thread(target=loop);self.thread.start()
 def finish(self):
  self.event.set();self.thread.join();return {'samples':len(self.rows),'max_rt_mono_step_ns':max((abs(b[3]-a[3]) for a,b in zip(self.rows,self.rows[1:])),default=0),'max_mono_raw_step_ns':max((abs(b[4]-a[4]) for a,b in zip(self.rows,self.rows[1:])),default=0)}
def stable(audit):
 assert e['source_archive_hashes']==source_gate()
 for key in ['libraries','dependencies','external','binaries']:
  assert all(sha(p)==v for p,v in audit[key].items()),key
 assert all(sha(v['object'])==v['object_sha'] and sha(v['source'])==v['source_sha'] and sha(v['dependency_file'])==v['dependency_sha'] for v in audit['translation_units'])
 assert sha(out/'native-release66-manual2s.cpp')==audit['helper_source_sha'];assert sha(out/'helper.o')==audit['helper_object_sha']
try:
 if args.stage=='build':
  normal=readcache(root/'build/CMakeCache.txt');inherit={k:v for k,v in normal.items() if k.startswith('ARENA_') and k!='ARENA_ENABLE_UBSAN' and v[0]!='INTERNAL'}
  for k in ['ARENA_ENABLE_RPC_TESTS','ARENA_ENABLE_POSTGRES_TESTS']:assert inherit[k][1]=='ON'
  for k in ['ARENA_POSTGRES_BIN','ARENA_POSTGRES_SHARE','ARENA_POSTGRES_TEST_PYTHON','ARENA_RUNTIME_TEST_PYTHON']:assert Path(inherit[k][1]).exists(),k
  gtest=normal['FETCHCONTENT_SOURCE_DIR_GOOGLETEST'][1];assert Path(gtest).is_dir();inherit['FETCHCONTENT_SOURCE_DIR_GOOGLETEST']=('PATH',gtest);inherit['FETCHCONTENT_FULLY_DISCONNECTED']=('BOOL','ON')
  e['inherited_config']=inherit;save()
  run('configure',['cmake','--preset','gcc15-release','-B',str(build),*[f'-D{k}:{typ}={value}' for k,(typ,value) in inherit.items()]])
  cfg=readcache(build/'CMakeCache.txt');assert cfg['CMAKE_BUILD_TYPE'][1]=='Release' and cfg['ARENA_ENABLE_UBSAN'][1].upper() in ['OFF','FALSE','0'];assert all(cfg[k][1]=='ON' for k in ['ARENA_ENABLE_RPC_TESTS','ARENA_ENABLE_POSTGRES_TESTS']);assert not any('-fsanitize' in cfg.get(k,('',''))[1] for k in ['CMAKE_CXX_FLAGS','CMAKE_EXE_LINKER_FLAGS']);e['release_config']=cfg;save()
  run('build',['cmake','--build',str(build),'--target','arena_lobby_service_tests','arena_lobby_room_coordinator_tests','-j2','--verbose'])
  svc,where=link_args('arena_lobby_service_tests');co,cowhere=link_args('arena_lobby_room_coordinator_tests')
  libs,objects,members=closure(svc,where);cl,ob,me=closure(co,cowhere);libs.update(cl);objects|=ob;members.update(me)
  tus,deps=compile_audit(objects,(out/'build.log').read_text())
  source=out/'native-release66-manual2s.cpp';source.write_bytes((cache/source.name).read_bytes());opts={}
  for line in (build/'tests/lobby/CMakeFiles/arena_lobby_service_tests.dir/flags.make').read_text().splitlines():
   if ' = ' in line:k,v=line.split(' = ',1);opts[k]=shlex.split(v)
  flags=opts['CXX_FLAGS'];assert '-O3' in flags and '-DNDEBUG' in flags and not any('-fsanitize' in x for x in flags)
  inc=[];words=opts['CXX_INCLUDES'];i=0
  while i<len(words):
   if words[i] in ['-I','-isystem']:
    if 'googletest' not in words[i+1]:inc.extend(words[i:i+2])
    i+=2
   else:
    if 'googletest' not in words[i]:inc.append(words[i])
    i+=1
  command=['/usr/bin/g++-15',*opts['CXX_DEFINES'],*inc,*flags,'-MD','-MF',str(out/'helper.o.d'),'-c',str(source),'-o',str(out/'helper.o')]
  run('compile-helper',command)
  filtered=[];removed=[];i=0
  while i<len(svc):
   word=svc[i]
   if word=='-o':filtered.extend(['-o',str(out/'helper')]);removed.append(svc[i:i+2]);i+=2;continue
   if word.endswith('.o'):
    assert 'arena_lobby_service_tests.dir' in word;removed.append([word]);i+=1;continue
   if 'libgtest' in word or '--wrap=' in word:removed.append([word]);i+=1;continue
   filtered.append(word);i+=1
  filtered.insert(filtered.index('-o'),str(out/'helper.o'));assert not any('gtest' in v or '--wrap=' in v for v in filtered)
  assert any('libarena_lobby_replay_archiver.a' in v for v in filtered) and any('libarena_room_worker.a' in v for v in filtered)
  e['link_derivation']={'original':svc,'filtered':filtered,'removed_test_arguments':removed,'cwd':str(where),'flags':opts};save();run('link-helper',filtered,cwd=where)
  run('nm-helper',['nm','-C',str(out/'helper')]);symbols=(out/'nm-helper.log').read_text()
  for name in ['ReplayArchiver::ReplayArchiver','RoomWorker::RoomWorker','LobbyAuthority::LobbyAuthority','RoomCoordinator::RoomCoordinator']:assert name in symbols,name
  assert 'testing::Test' not in symbols and '__wrap_fdatasync' not in symbols
  bins=[out/'helper',build/'tests/lobby/arena_lobby_room_coordinator_tests',build/'tests/lobby/arena_lobby_service_tests'];external={}
  for binary in bins:
   run('ldd-'+binary.name,['ldd',str(binary)])
   for line in (out/('ldd-'+binary.name+'.log')).read_text().splitlines():
    for v in line.split():
     if v.startswith('/') and Path(v).is_file():external[v]=sha(v)
  assert not any('libubsan' in p or 'libasan' in p or 'libtsan' in p for p in external)
  for value in shlex.split((out/'helper.o.d').read_text().replace('\\\n',' ').split(':',1)[1]):
   p=Path(value);p=p if p.is_absolute() else root/p
   if p.is_file():deps[str(p.resolve())]=sha(p)
  audit={'translation_units':tus,'dependencies':deps,'libraries':libs,'archive_members':members,'external':external,'binaries':{str(p):sha(p) for p in bins},'helper_source_sha':sha(source),'helper_object_sha':sha(out/'helper.o'),'helper_compile_command':command,'helper_link_command':filtered,'external_scope':'System DSO compiler flags unasserted; no sanitizer claim'}
  (out/'build-audit.json').write_text(json.dumps(audit,indent=2));stable(audit);e['stage']='built; waiting Co22 window';save();print(json.dumps({'out':str(out),'compiled_tus':len(tus),'dependencies':len(deps),'stage':e['stage']}),flush=True)
 elif args.stage=='sanity':
  assert e['stage']=='built; waiting Co22 window';audit=json.loads((out/'build-audit.json').read_text());stable(audit)
  inventory=json.loads(shell(['ctest','--test-dir',str(build),'-N','--show-only=json-v1']));(out/'ctest-inventory.json').write_text(json.dumps(inventory,indent=2));binary=build/'tests/lobby/arena_lobby_room_coordinator_tests'
  selected=[v['name'] for v in inventory['tests'] if v.get('command') and v['command'][0]==str(binary)];assert len(selected)==len(set(selected))==22
  expected={a+'.'+b for a,b in re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)',(root/'tests/lobby/RoomCoordinatorTest.cpp').read_text())};assert set(selected)==expected
  clock=Clocks('sanity-raw-clocks.csv');clock.start()
  try:run('ctest',['ctest','--test-dir',str(build),'--output-on-failure','--no-tests=error','-j1','--output-junit',str(out/'junit.xml'),'-R','^('+'|'.join(re.escape(v) for v in selected)+')$'])
  finally:e['sanity_raw_clocks']=clock.finish();save()
  cases=ET.parse(out/'junit.xml').getroot().findall('.//testcase');assert len(cases)==22 and {v.get('name') for v in cases}==set(selected) and not any(v.find(k) is not None for v in cases for k in ['failure','error','skipped']);stable(audit);e['sanity_passed']=22;e['stage']='Co22 passed; waiting native diagnostic window';save()
 else:
  assert e['stage']=='Co22 passed; waiting native diagnostic window' and e['sanity_passed']==22 and not e.get('native_pid');audit=json.loads((out/'build-audit.json').read_text());stable(audit)
  state=out/'measurement';assert not state.exists();state.mkdir();clock=Clocks('native-raw-clocks.csv');clock.start()
  try:
   with (out/'run.log').open('w') as log:
    p=subprocess.Popen([str(out/'helper'),str(state)],cwd=root,stdout=log,stderr=subprocess.STDOUT,preexec_fn=no_core);e['native_pid']=p.pid;save();print(json.dumps({'stage':'single diagnostic live','pid':p.pid,'out':str(out)}),flush=True);rc=p.wait()
  finally:e['native_raw_clocks']=clock.finish();save()
  e['native_exit']=rc;e['native_pid_gone']=not Path('/proc',str(p.pid)).exists();lines=[s for s in (out/'run.log').read_text().splitlines() if s.startswith(('PROCESS ','BOOTSTRAP_COMPLETE','WARMUP ','ACTUAL_STATE ','MEASUREMENT ','PHYSICAL_BARRIER ','ARCHIVE_CLOSED ','RESULT ','CLOSE_FAILURE ','DIAGNOSTIC_ERROR '))];e['summary_lines']=lines;result={}
  for line in lines:
   if line.startswith('RESULT '):
    result={k:int(v) if v.isdigit() else v for k,v in (part.split('=',1) for part in line.split()[1:])}
  e['result']=result;e['graceful_physical_closed']=bool(result.get('closed')==1 and any(v.startswith('PHYSICAL_BARRIER proven=1') for v in lines));e['fd_thread_baseline_returned']=bool(result and result.get('fd_before')==result.get('fd_after') and result.get('threads_before')==result.get('threads_after'))
  if e['graceful_physical_closed']:
   # Copy the reviewed offline decoder, adapting only its output-location
   # containment guard; it never opens/recover/truncates a journal writer.
   decoder=(root/'.cache/day35-fairness/audit-component-wal.py').read_text();old="assert run.is_relative_to(root/'.cache/day35-fairness')";assert old in decoder;decoder=decoder.replace(old,"assert run.is_relative_to(root/'.cache/release66-diagnostic')")
   path=out/'audit-component-wal.py';path.write_text(decoder);run('offline-wal-audit',[sys.executable,str(path),str(state)]);e['wal_audit']=json.loads((state/'offline-wal-summary.json').read_text())
  stable(audit);e['stage']='single manual2s diagnostic terminal';save();print(json.dumps({'out':str(out),'rc':rc,'result':result,'physical_closed':e['graceful_physical_closed'],'fd_thread_returned':e['fd_thread_baseline_returned'],'p99_ms':None,'formal_slo':False}),flush=True);sys.exit(rc if rc else (0 if e['graceful_physical_closed'] and e['fd_thread_baseline_returned'] else 3))
except BaseException as ex:
 if isinstance(ex,SystemExit):raise
 e['stage']='failed; no automatic retry or later stage';e['error']=repr(ex);save();raise
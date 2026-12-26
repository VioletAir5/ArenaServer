from pathlib import Path
import argparse,subprocess,json,hashlib,os,time,resource,threading,csv,shlex,sys,re,tarfile,io,xml.etree.ElementTree as ET
root=Path(__file__).resolve().parents[2];cache=Path(__file__).resolve().parent
BASE='66a26858dd4a14df23fe5bf37a4d9c17e14be28a'
parent=root/'.cache/release66-diagnostic/release66-20261106-005457'
helper_cache=root/'.cache/release66-diagnostic/native-release66-co128-manual2s.cpp'
parser=argparse.ArgumentParser()
parser.add_argument('stage',choices=['build','sanity','diagnose'])
parser.add_argument('--commit',required=True)
parser.add_argument('--private-header',required=True)
parser.add_argument('--out',required=True)
args=parser.parse_args()
assert args.private_header=='services/lobby/src/RoomJobIndex.h'
out=Path(args.out).resolve();assert out.is_relative_to(cache) and out!=cache
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
pmeta=json.loads((parent/'evidence.json').read_text())
prior=json.loads((parent/'build-audit.json').read_text())
co_source='services/lobby/src/RoomCoordinator.cpp';test_source='tests/lobby/RoomCoordinatorTest.cpp'
private=Path(args.private_header)
assert not private.is_absolute() and '..' not in private.parts and private.suffix in ('.h','.hpp')
assert private.is_relative_to(Path('services/lobby/src'))
allowed={co_source,test_source,private.as_posix()}
def git(*words):return subprocess.check_output(['git',*words],cwd=root,text=True)
def source_gate():
 assert re.fullmatch('[0-9a-f]{40}',args.commit) and git('rev-parse','HEAD').strip()==args.commit
 assert not git('status','--porcelain=v1','--untracked-files=all')
 changed=set(git('diff','--name-only',BASE,args.commit).splitlines())
 assert changed and changed<=allowed,(changed,allowed)
 assert co_source in changed and (root/private).is_file()
 result={}
 with tarfile.open(fileobj=io.BytesIO(subprocess.check_output(['git','archive',args.commit,'shared','services','domain','tests','CMakeLists.txt','CMakePresets.json'],cwd=root))) as archive:
  for member in archive.getmembers():
   p=Path(member.name)
   if not member.isfile() or (p.suffix not in ('.cpp','.cc','.c','.h','.hpp','.proto','.cmake') and p.name not in ('CMakeLists.txt','CMakePresets.json')):continue
   data=archive.extractfile(member).read();assert (root/p).read_bytes()==data,member.name
   result[member.name]=hashlib.sha256(data).hexdigest()
 for key,value in os.environ.items():
  if key=='LD_PRELOAD' or key.startswith(('ARENA_TEST_CLOCK','ARENA_CLOCK_')):assert not value,key
 assert not any('-fsanitize' in os.environ.get(k,'') for k in ('CXXFLAGS','CFLAGS','LDFLAGS'))
 assert not any(os.environ.get(k) for k in ('GTEST_FILTER','GTEST_SHARD_INDEX','GTEST_TOTAL_SHARDS','CTEST_PARALLEL_LEVEL'))
 return result,sorted(changed)
def inherited_stable():
 assert pmeta['source_commit']==BASE and pmeta['sanity_passed']==22
 for name in ('libraries','dependencies','external','binaries'):
  for p,digest in prior[name].items():
   # Original source files may have changed in the new authorized commit;
   # every old product, object, .d, archive and unchanged source stays exact.
   if name=='dependencies' and Path(p) in {root/v for v in allowed}:continue
   assert sha(p)==digest,(name,p)
 for tu in prior['translation_units']:
  assert sha(tu['object'])==tu['object_sha'] and sha(tu['dependency_file'])==tu['dependency_sha']
  if Path(tu['source']) not in {root/v for v in allowed}:assert sha(tu['source'])==tu['source_sha']
 assert sha(parent/'helper.o')==prior['helper_object_sha']
 assert sha(helper_cache)=='4dc9bf310336ca565ff88d98a76a8f33528ac33ea31f820175ae07c963d03be3'
inherited_stable();sources,changed=source_gate()
if args.stage=='build':
 assert not out.exists();out.mkdir()
 e={'source_commit':args.commit,'source_hashes':sources,'changed_paths':changed,'allowed_paths':sorted(allowed),'parent':str(parent),'parent_audit_sha':sha(parent/'build-audit.json'),'parent_evidence_sha':sha(parent/'evidence.json'),'runner_sha':sha(__file__),'commands':[],'forced':False,'formal_slo':False,'p99_ms':None,'scope':'unscored Co128 manual 1000 normal rooms; production Service maxBatch64 versus helper128 remains an explicit configuration difference; standalone audited incremental closure, not a fresh CMake cold build'}
else:
 e=json.loads((out/'evidence.json').read_text())
 assert e['source_commit']==args.commit and e['source_hashes']==sources and e['allowed_paths']==sorted(allowed)
 assert e['runner_sha']==sha(__file__)
 assert e['parent_audit_sha']==sha(parent/'build-audit.json') and e['parent_evidence_sha']==sha(parent/'evidence.json')
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def no_core():resource.setrlimit(resource.RLIMIT_CORE,(0,0))
def run(label,command,cwd=root,allowed_rc=(0,)):
 row={'label':label,'command':list(map(str,command)),'cwd':str(cwd)};start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  log.write(shlex.join(list(map(str,command)))+'\n');log.flush()
  child=subprocess.Popen(command,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,preexec_fn=no_core)
  row['pid']=child.pid;e['commands'].append(row);save()
  print(json.dumps({'live':label,'pid':child.pid,'out':str(out)}),flush=True);rc=child.wait()
 row.update(rc=rc,seconds=time.monotonic()-start,pid_gone=not Path('/proc',str(child.pid)).exists());save()
 print(json.dumps({'terminal':label,'rc':rc}),flush=True)
 assert rc in allowed_rc,(label,rc)
 return rc
class Clocks:
 def __init__(self,name):self.done=threading.Event();self.rows=[];self.name=name
 def start(self):
  def loop():
   with (out/self.name).open('w',newline='') as f:
    writer=csv.writer(f);writer.writerow(['realtime_ns','monotonic_ns','monotonic_raw_ns','rt_minus_mono_ns','mono_minus_raw_ns'])
    while not self.done.is_set():
     r=time.clock_gettime_ns(time.CLOCK_REALTIME);m=time.clock_gettime_ns(time.CLOCK_MONOTONIC);raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
     row=[r,m,raw,r-m,m-raw];self.rows.append(row);writer.writerow(row);f.flush();self.done.wait(.01)
  self.thread=threading.Thread(target=loop);self.thread.start()
 def finish(self):
  self.done.set();self.thread.join()
  return {'samples':len(self.rows),'max_rt_mono_step_ns':max((abs(b[3]-a[3]) for a,b in zip(self.rows,self.rows[1:])),default=0),'max_mono_raw_step_ns':max((abs(b[4]-a[4]) for a,b in zip(self.rows,self.rows[1:])),default=0)}
def stable():
 inherited_stable();assert source_gate()[0]==e['source_hashes']
 assert all(sha(p)==v for p,v in e['artifacts'].items())
def dep_hashes(dep,cwd):
 result={}
 for token in shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1]):
  p=Path(token);p=p if p.is_absolute() else cwd/p
  if p.is_file():result[str(p.resolve())]=sha(p)
 return result
compile_entries=json.loads((parent/'build/compile_commands.json').read_text())
def original_cwd(source):
 entries=[v for v in compile_entries if Path(v['file'])==root/source];assert len(entries)==1
 return Path(entries[0]['directory'])
def compile_current(source,label,old_tu):
 command=shlex.split(old_tu['command'])
 obj=out/(label+'.cpp.o');dep=Path(str(obj)+'.d')
 command[command.index('-o')+1]=str(obj)
 assert command[command.index('-c')+1]==str(root/source)
 command+=['-MD','-MF',str(dep)]
 assert '-O3' in command and '-DNDEBUG' in command and not any('-fsanitize' in w for w in command)
 run('compile-'+label,command,cwd=original_cwd(source))
 assert obj.is_file() and dep.is_file()
 return obj,dep,command
def replace_link(command,cwd,new_obj,new_bin,new_co,old_obj):
 answer=[];replaced={'object':0,'co':0,'output':0};i=0
 while i<len(command):
  word=command[i]
  if word=='-o':answer+=['-o',str(new_bin)];replaced['output']+=1;i+=2;continue
  if word.endswith('.o'):
   assert (cwd/word).resolve()==Path(old_obj).resolve(),word
   answer.append(str(new_obj));replaced['object']+=1
  elif (cwd/word).resolve()==Path(old_co).resolve():answer.append(str(new_co));replaced['co']+=1
  else:answer.append(word)
  i+=1
 assert replaced=={'object':1,'co':1,'output':1},replaced
 return answer
old_co=next(p for p in prior['libraries'] if Path(p).name=='libarena_lobby_room_coordinator.a')
try:
 if args.stage=='build':
  tus={str(Path(t['source']).relative_to(root)):t for t in prior['translation_units'] if Path(t['source']).is_relative_to(root)}
  co_obj,co_dep,co_cmd=compile_current(co_source,'RoomCoordinator',tus[co_source])
  test_obj,test_dep,test_cmd=compile_current(test_source,'RoomCoordinatorTest',tus[test_source])
  new_co=out/'libarena_lobby_room_coordinator.a'
  run('archive',['/usr/bin/ar','qc',str(new_co),str(co_obj)]);run('ranlib',['/usr/bin/ranlib',str(new_co)])
  assert subprocess.check_output(['ar','t',str(new_co)],text=True).splitlines()==[co_obj.name]
  assert hashlib.sha256(subprocess.check_output(['ar','p',str(new_co),co_obj.name])).hexdigest()==sha(co_obj)
  service_cwd=Path(pmeta['link_derivation']['cwd'])
  co_link_path=parent/'build/tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt'
  co_cwd=co_link_path.parents[2]
  co_link=replace_link(shlex.split(co_link_path.read_text()),co_cwd,test_obj,out/'co-tests',new_co,tus[test_source]['object'])
  co_link.append('-Wl,-Map='+str(out/'co-tests.map'));run('link-co-tests',co_link,cwd=co_cwd)
  helper=out/'native-release66-co128-manual2s.cpp';helper.write_bytes(helper_cache.read_bytes())
  helper_obj=out/'helper.o';helper_dep=out/'helper.o.d'
  helper_cmd=prior['helper_compile_command'][:]
  for old,new in ((str(parent/'native-release66-manual2s.cpp'),str(helper)),(str(parent/'helper.o'),str(helper_obj)),(str(parent/'helper.o.d'),str(helper_dep))):
   assert old in helper_cmd;helper_cmd=[new if w==old else w for w in helper_cmd]
  run('compile-helper',helper_cmd)
  helper_link=replace_link(prior['helper_link_command'],service_cwd,helper_obj,out/'helper',new_co,parent/'helper.o')
  assert not any('gtest' in w or '--wrap=' in w for w in helper_link)
  helper_link.append('-Wl,-Map='+str(out/'helper.map'));run('link-helper',helper_link,cwd=service_cwd)
  run('nm-helper',['nm','-C',str(out/'helper')]);symbols=(out/'nm-helper.log').read_text()
  for symbol in ('ReplayArchiver::ReplayArchiver','RoomWorker::RoomWorker','LobbyAuthority::LobbyAuthority','RoomCoordinator::RoomCoordinator'):assert symbol in symbols,symbol
  assert 'testing::Test' not in symbols and '__wrap_fdatasync' not in symbols and 'day35_authority_phase_variant_marker' not in symbols and 'day35_coordinator_phase_variant_marker' not in symbols
  for name in ('helper','co-tests'):
   text=(out/(name+'.map')).read_text()
   assert str(new_co)+'('+co_obj.name+')' in text
   assert str(old_co)+'(' not in text
  artifacts={}
  for dep,cwd in ((co_dep,original_cwd(co_source)),(test_dep,co_cwd),(helper_dep,root)):artifacts.update(dep_hashes(dep,cwd))
  assert str(root/private) in artifacts,'new private helper must actually enter the compiled dependency closure'
  for name in ('helper','co-tests'):
   run('ldd-'+name,['ldd',str(out/name)])
   for line in (out/('ldd-'+name+'.log')).read_text().splitlines():
    for w in line.split():
     if w.startswith('/') and Path(w).is_file():artifacts[w]=sha(w)
  assert not any(x in p for p in artifacts for x in ('libubsan','libasan','libtsan'))
  for p in (co_obj,co_dep,test_obj,test_dep,helper_obj,helper_dep,new_co,helper,out/'helper',out/'co-tests',out/'helper.map',out/'co-tests.map'):artifacts[str(p)]=sha(p)
  e['artifacts']=artifacts;e['fresh_compile_commands']=[co_cmd,test_cmd,helper_cmd];e['links']=[co_link,helper_link];e['new_co_archive_sha']=sha(new_co)
  e['inherited_translation_units']=[t for t in prior['translation_units'] if t['source'] not in (str(root/co_source),str(root/test_source))]
  e['inherited_scope']='Parent audited artifact set is a conservative superset; final helper/test maps show actually extracted archive members. Old test objects are never linked into the helper.'
  e['stage']='built; waiting independent sanity permission';stable();save()
  print(json.dumps({'stage':e['stage'],'out':str(out),'helper_sha':sha(out/'helper'),'fresh_tus':3,'inherited_tus':len(e['inherited_translation_units'])}),flush=True)
 elif args.stage=='sanity':
  assert e['stage']=='built; waiting independent sanity permission';stable()
  run('list-tests',[str(out/'co-tests'),'--gtest_list_tests'])
  selected=[];suite=None
  for line in (out/'list-tests.log').read_text().splitlines()[1:]:
   text=line.split('#',1)[0].rstrip()
   if not text:continue
   if not line[0].isspace() and text.endswith('.'):suite=text
   elif line[0].isspace() and suite:selected.append(suite+text.strip())
  expected={a+'.'+b for a,b in re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)',(root/test_source).read_text())}
  baseline=json.loads((parent/'ctest-inventory.json').read_text())
  old={t['name'] for t in baseline['tests'] if t.get('command') and t['command'][0]==str(parent/'build/tests/lobby/arena_lobby_room_coordinator_tests')}
  assert len(old)==22 and old<=set(selected)
  assert len(selected)==len(set(selected)) and set(selected)==expected and not any('DISABLED_' in v for v in selected)
  ctest=out/'ctest';ctest.mkdir();lines=[]
  for name in selected:
   assert re.fullmatch(r'[A-Za-z0-9_]+\.[A-Za-z0-9_]+',name)
   lines.append('add_test([=['+name+']=] [=['+str(out/'co-tests')+']=] [=[--gtest_filter='+name+']=] [=[--gtest_also_run_disabled_tests]=])')
   lines.append('set_tests_properties([=['+name+']=] PROPERTIES WORKING_DIRECTORY [=['+str(out)+']=] SKIP_REGULAR_EXPRESSION [=[\\[  SKIPPED \\]]=])')
  (ctest/'CTestTestfile.cmake').write_text('\n'.join(lines)+'\n')
  run('ctest-inventory',['ctest','--test-dir',str(ctest),'-N','--show-only=json-v1'])
  inventory=json.loads((out/'ctest-inventory.log').read_text().split('\n',1)[1]);assert {v['name'] for v in inventory['tests']}==expected
  clock=Clocks('sanity-raw-clocks.csv');clock.start()
  try:run('ctest',['ctest','--test-dir',str(ctest),'--output-on-failure','--no-tests=error','-j1','--output-junit',str(out/'junit.xml')])
  finally:e['sanity_raw_clocks']=clock.finish();save()
  cases=ET.parse(out/'junit.xml').getroot().findall('.//testcase')
  assert len(cases)==len(expected) and {v.get('name') for v in cases}==expected
  assert not any(v.find(k) is not None for v in cases for k in ('failure','error','skipped'))
  e['sanity_cases']=selected;e['old_22_preserved']=True;e['sanity_scope']='independent CTest registrations from new binary plus exact current source suite; ordinary project Debug CMake acceptance is separate'
  e['stage']='sanity passed; waiting independent diagnostic permission';stable();save()
 else:
  assert e['stage']=='sanity passed; waiting independent diagnostic permission' and not e.get('native_pid');stable()
  state=out/'measurement';assert not state.exists();state.mkdir();clock=Clocks('diagnostic-raw-clocks.csv');clock.start()
  try:
   with (out/'run.log').open('w') as log:
    child=subprocess.Popen([str(out/'helper'),str(state)],cwd=root,stdout=log,stderr=subprocess.STDOUT,preexec_fn=no_core)
    e['native_pid']=child.pid;save();print(json.dumps({'live':'single 2s diagnostic','pid':child.pid,'out':str(out)}),flush=True);rc=child.wait()
  finally:e['diagnostic_raw_clocks']=clock.finish();save()
  e['native_exit']=rc;e['pid_gone']=not Path('/proc',str(child.pid)).exists()
  lines=[v for v in (out/'run.log').read_text().splitlines() if v.startswith(('PROCESS ','BOOTSTRAP_COMPLETE','WARMUP ','MEASUREMENT ','ACTUAL_STATE ','PHYSICAL_BARRIER ','ARCHIVE_CLOSED ','RESULT ','CLOSE_FAILURE ','DIAGNOSTIC_ERROR '))]
  e['summary_lines']=lines;result={}
  for line in lines:
   if line.startswith('RESULT '):result={k:int(v) if v.isdigit() else v for k,v in (part.split('=',1) for part in line.split()[1:])}
  e['result']=result;e['physical_closed']=bool(result.get('closed')==1 and any(v.startswith('PHYSICAL_BARRIER proven=1') for v in lines))
  e['fd_thread_baseline_returned']=bool(result and result.get('fd_before')==result.get('fd_after') and result.get('threads_before')==result.get('threads_after'))
  if e['physical_closed']:
   decoder=(root/'.cache/day35-fairness/audit-component-wal.py').read_text();needle="assert run.is_relative_to(root/'.cache/day35-fairness')";assert needle in decoder
   decoder=decoder.replace(needle,"assert run.is_relative_to(root/'.cache/co-optimized-release')")
   path=out/'audit-component-wal.py';path.write_text(decoder);run('offline-wal-audit',[sys.executable,str(path),str(state)])
   e['wal_audit']=json.loads((state/'offline-wal-summary.json').read_text())
  stable();e['stage']='single diagnostic terminal; no automatic rerun';save()
  print(json.dumps({'terminal':'diagnostic','native_exit':rc,'result':result,'physical_closed':e['physical_closed'],'formal_slo':False,'p99_ms':None}),flush=True)
  sys.exit(rc if rc else (0 if e['physical_closed'] and e['fd_thread_baseline_returned'] else 3))
except BaseException as ex:
 if isinstance(ex,SystemExit):raise
 e['stage']='ToolGap/failure; no automatic retry';e['error']=repr(ex);save();raise

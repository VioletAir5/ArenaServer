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
allowed={co_source,test_source,private.as_posix(),'services/lobby/include/lobby/LobbyAuthority.h','services/lobby/src/LobbyAuthority.cpp','tests/lobby/LobbyAuthorityTest.cpp','shared/include/persistence/AtomicJournal.h','shared/src/persistence/AtomicJournal.cpp','tests/shared/persistence/AtomicJournalTest.cpp','tests/shared/persistence/CMakeLists.txt','services/lobby/include/lobby/RoomDirectory.h','services/lobby/src/RoomDirectory.cpp','tests/lobby/RoomMigrationTest.cpp'}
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
bcaf=root/'.cache/co-optimized-release/optimized-bcaf78e'
bcaf_meta=json.loads((bcaf/'evidence.json').read_text())
def bcaf_stable():
 for path,digest in bcaf_meta['artifacts'].items():
  if Path(path) in {root/v for v in allowed}:continue
  assert sha(path)==digest,('bcaf artifact',path)
wake=root/'.cache/authority-wake-release/wake-47eda331'
wake_meta=json.loads((wake/'evidence.json').read_text())
def wake_stable():
 for path,digest in wake_meta['artifacts'].items():
  if Path(path) in {root/v for v in allowed}:continue
  assert sha(path)==digest,('wake artifact',path)
reclaim_parent=root/'.cache/snapshot-reclaim-release/reclaim-1efa868f'
reclaim_meta=json.loads((reclaim_parent/'evidence.json').read_text())
def reclaim_stable():
 for path,digest in reclaim_meta['artifacts'].items():
  if Path(path) in {root/v for v in allowed}:continue
  assert sha(path)==digest,('reclaim artifact',path)
reclaim_stable();wake_stable();bcaf_stable();inherited_stable();sources,changed=source_gate()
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
 reclaim_stable();wake_stable();bcaf_stable();inherited_stable();assert source_gate()[0]==e['source_hashes']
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
old_libs={name:Path(next(p for p in prior['libraries'] if Path(p).name==name)) for name in ['libarena_lobby_room_coordinator.a','libarena_lobby_authority.a','libarena_lobby_replay_archiver.a','libarena_lobby_migration.a','libarena_lobby_replay.a','libarena_room_worker.a','libarena_shared.a']}
inherited_archives={'libarena_room_worker.a','libarena_shared.a'}
library_replacements={old:(reclaim_parent/name if name in inherited_archives else out/name) for name,old in old_libs.items()}
def replace_link(command,cwd,new_obj,new_bin,old_obj):
 answer=[];objects=0;outputs=0;seen=set()
 expected={old for old in library_replacements if any((cwd/w).resolve()==old for w in command)}
 assert len(expected) in (6,7)
 i=0
 while i<len(command):
  word=command[i];resolved=(cwd/word).resolve()
  if word=='-o':answer+=['-o',str(new_bin)];outputs+=1;i+=2;continue
  if word.endswith('.o'):
   assert resolved==Path(old_obj).resolve(),word
   answer.append(str(new_obj));objects+=1
  elif resolved in library_replacements:
   assert resolved not in seen;seen.add(resolved);answer.append(str(library_replacements[resolved]))
  elif Path(word).name=='libarena_lobby_service.a':
   # Prior actual maps prove this AH-dependent archive was not extracted.
   # Omit it entirely so stale AH Service code cannot enter either ELF.
   pass
  else:answer.append(word)
  i+=1
 assert objects==1 and outputs==1 and seen==expected
 assert not any(Path(w).name=='libarena_lobby_service.a' for w in answer)
 return answer

try:
 if args.stage=='build':
  tus={str(Path(t['source']).relative_to(root)):t for t in prior['translation_units'] if Path(t['source']).is_relative_to(root)}
  fresh={}
  for source,label in [
   ('services/lobby/src/LobbyAuthority.cpp','LobbyAuthority'),
   (co_source,'RoomCoordinator'),
   ('services/lobby/src/ReplayArchiver.cpp','ReplayArchiver'),
   ('services/lobby/src/RoomDirectory.cpp','RoomDirectory'),
   ('services/lobby/src/RoomMigration.cpp','RoomMigration'),
   ('services/lobby/src/ReplayArchive.cpp','ReplayArchive'),
   ('services/lobby/src/ReplayArchiveView.cpp','ReplayArchiveView'),
   (test_source,'RoomCoordinatorTest')]:
   obj,dep,command=compile_current(source,label,tus[source]);fresh[source]=(obj,dep,command)
   assert not any(w.startswith(('-include','-fpch','-fsanitize')) for w in command)
  new_products={str(Path(tus[source]['object']).resolve()):value[0] for source,value in fresh.items() if source!=test_source}
  for old_archive,new_archive in library_replacements.items():
   if new_archive.parent!=out:continue
   members=prior['archive_members'][str(old_archive)]
   objects=[new_products.get(str(Path(v['object']).resolve()),Path(v['object'])) for v in members]
   run('archive-'+new_archive.stem,['/usr/bin/ar','qc',str(new_archive),*map(str,objects)])
   run('ranlib-'+new_archive.stem,['/usr/bin/ranlib',str(new_archive)])
   assert subprocess.check_output(['ar','t',str(new_archive)],text=True).splitlines()==[v['member'] for v in members]
   for member,obj in zip(members,objects):
    assert member['member']==obj.name
    assert hashlib.sha256(subprocess.check_output(['ar','p',str(new_archive),member['member']])).hexdigest()==sha(obj)
  co_obj,co_dep,co_cmd=fresh[co_source];test_obj,test_dep,test_cmd=fresh[test_source]
  service_cwd=Path(pmeta['link_derivation']['cwd'])
  co_link_path=parent/'build/tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt'
  co_cwd=co_link_path.parents[2]
  co_link=replace_link(shlex.split(co_link_path.read_text()),co_cwd,test_obj,out/'co-tests',tus[test_source]['object'])
  co_link.append('-Wl,-Map='+str(out/'co-tests.map'));run('link-co-tests',co_link,cwd=co_cwd)
  helper=out/'native-release66-co128-manual2s.cpp';helper.write_bytes(helper_cache.read_bytes())
  helper_obj=out/'helper.o';helper_dep=out/'helper.o.d'
  helper_cmd=prior['helper_compile_command'][:]
  for old,new in ((str(parent/'native-release66-manual2s.cpp'),str(helper)),(str(parent/'helper.o'),str(helper_obj)),(str(parent/'helper.o.d'),str(helper_dep))):
   assert old in helper_cmd;helper_cmd=[new if w==old else w for w in helper_cmd]
  run('compile-helper',helper_cmd)
  helper_link=replace_link(prior['helper_link_command'],service_cwd,helper_obj,out/'helper',parent/'helper.o')
  assert not any('gtest' in w or '--wrap=' in w for w in helper_link)
  helper_link.append('-Wl,-Map='+str(out/'helper.map'));run('link-helper',helper_link,cwd=service_cwd)
  run('nm-helper',['nm','-C',str(out/'helper')]);symbols=(out/'nm-helper.log').read_text()
  for symbol in ('ReplayArchiver::ReplayArchiver','RoomWorker::RoomWorker','LobbyAuthority::LobbyAuthority','RoomCoordinator::RoomCoordinator'):assert symbol in symbols,symbol
  assert 'service::lobby::RoomDirectory::weakRecord(' in symbols
  assert 'testing::Test' not in symbols and '__wrap_fdatasync' not in symbols and 'day35_authority_phase_variant_marker' not in symbols and 'day35_coordinator_phase_variant_marker' not in symbols
  for name,command,cwd in [('helper',helper_link,service_cwd),('co-tests',co_link,co_cwd)]:
   text=(out/(name+'.map')).read_text()
   for old,new in library_replacements.items():
    required={'libarena_lobby_room_coordinator.a':['RoomCoordinator.cpp.o'],'libarena_lobby_authority.a':['LobbyAuthority.cpp.o'],'libarena_lobby_replay_archiver.a':['ReplayArchiver.cpp.o'],'libarena_lobby_migration.a':['RoomDirectory.cpp.o','RoomMigration.cpp.o'],'libarena_lobby_replay.a':['ReplayArchive.cpp.o','ReplayArchiveView.cpp.o'],'libarena_room_worker.a':['RoomWorker.cpp.o'],'libarena_shared.a':['AtomicJournal.cpp.o']}[new.name]
    if str(new) in command:
     for member in required:assert str(new)+'('+member+')' in text
    for raw in [str(old),'../../services/lobby/'+old.name,'../../services/room/worker/'+old.name,'../../shared/'+old.name]:assert raw+'(' not in text
   assert 'LobbyService.cpp.o' not in text and 'LobbyServiceTest.cpp.o' not in text
  artifacts={}
  for source,(obj,dep,command) in fresh.items():
   artifacts.update(dep_hashes(dep,original_cwd(source)))
  artifacts.update(dep_hashes(helper_dep,root))
  assert str(root/'services/lobby/include/lobby/LobbyAuthority.h') in artifacts
  assert str(root/private) in artifacts,'new private helper must actually enter the compiled dependency closure'
  for name in ('helper','co-tests'):
   run('ldd-'+name,['ldd',str(out/name)])
   for line in (out/('ldd-'+name+'.log')).read_text().splitlines():
    for w in line.split():
     if w.startswith('/') and Path(w).is_file():artifacts[w]=sha(w)
  assert not any(x in p for p in artifacts for x in ('libubsan','libasan','libtsan'))
  for p in [*[p for obj,dep,command in fresh.values() for p in (obj,dep)],*library_replacements.values(),helper_obj,helper_dep,helper,out/'helper',out/'co-tests',out/'helper.map',out/'co-tests.map']:artifacts[str(p)]=sha(p)
  e['artifacts']=artifacts;e['fresh_compile_commands']=[*[v[2] for v in fresh.values()],helper_cmd];e['links']=[co_link,helper_link];e['new_archive_hashes']={p.name:sha(p) for p in library_replacements.values()}
  header=root/'services/lobby/include/lobby/RoomDirectory.h'
  excluded={'services/lobby/src/LobbyAuthority.cpp',co_source,'services/lobby/src/ReplayArchiver.cpp','services/lobby/src/LobbyService.cpp',test_source,'tests/lobby/LobbyServiceTest.cpp','services/lobby/src/RoomDirectory.cpp','services/lobby/src/RoomMigration.cpp','services/lobby/src/ReplayArchive.cpp','services/lobby/src/ReplayArchiveView.cpp'}
  observed=set()
  for t in prior['translation_units']:
   relative=str(Path(t['source']).relative_to(root)) if Path(t['source']).is_relative_to(root) else None
   replacement=reclaim_meta['fresh_source_products'].get(relative)
   dep=Path(replacement['dependency_file'] if replacement else t['dependency_file'])
   if str(header) in dep_hashes(dep,Path(t['object']).parent):observed.add(relative)
  assert observed==excluded,observed
  for source,(obj,dep,command) in fresh.items():assert str(header) in dep_hashes(dep,original_cwd(source))
  assert str(header) in dep_hashes(helper_dep,root)
  inherited=[]
  for t in prior['translation_units']:
   relative=str(Path(t['source']).relative_to(root)) if Path(t['source']).is_relative_to(root) else None
   if relative in excluded:continue
   value=t.copy()
   if relative in {'services/room/worker/src/RoomWorker.cpp','shared/src/persistence/AtomicJournal.cpp'}:
    current=reclaim_meta['fresh_source_products'][relative]
    value.update(object=current['object'],object_sha=reclaim_meta['artifacts'][current['object']],dependency_file=current['dependency_file'],dependency_sha=reclaim_meta['artifacts'][current['dependency_file']],source_sha=reclaim_meta['source_hashes'][relative],inherited_from=str(reclaim_parent/'evidence.json'))
    command=next(c for c in reclaim_meta['fresh_compile_commands'] if '-c' in c and c[c.index('-c')+1]==str(root/relative))
    value['command']=shlex.join(command);value['actual_commands']=[shlex.join(command)]
   inherited.append(value)
  e['inherited_translation_units']=inherited
  assert len(inherited)==45
  e['excluded_unused_header_dependents']=['services/lobby/src/LobbyService.cpp','tests/lobby/LobbyServiceTest.cpp']
  e['directory_header_dependency_closure']=sorted(observed)
  e['fresh_source_products']={source:{'object':str(v[0]),'dependency_file':str(v[1])} for source,v in fresh.items()}
  e['reclaim_parent_evidence_sha']=sha(reclaim_parent/'evidence.json')
  e['fresh_archive_names']=[p.name for p in library_replacements.values() if p.parent==out]
  e['inherited_archives']={str(p):sha(p) for p in library_replacements.values() if p.parent!=out}

  e['inherited_scope']='Parent audited artifact set is a conservative superset; final helper/test maps show actually extracted archive members. Old test objects are never linked into the helper.'
  e['stage']='built; waiting independent sanity permission';stable();save()
  print(json.dumps({'stage':e['stage'],'out':str(out),'helper_sha':sha(out/'helper'),'fresh_tus':9,'inherited_tus':len(e['inherited_translation_units'])}),flush=True)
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
  assert len(selected)==32,selected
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
   decoder=decoder.replace(needle,"assert run.is_relative_to(root/'.cache/weak-record-release')")
   path=out/'audit-component-wal.py';path.write_text(decoder);run('offline-wal-audit',[sys.executable,str(path),str(state)])
   e['wal_audit']=json.loads((state/'offline-wal-summary.json').read_text())
  stable();e['stage']='single diagnostic terminal; no automatic rerun';save()
  print(json.dumps({'terminal':'diagnostic','native_exit':rc,'result':result,'physical_closed':e['physical_closed'],'formal_slo':False,'p99_ms':None}),flush=True)
  sys.exit(rc if rc else (0 if e['physical_closed'] and e['fd_thread_baseline_returned'] else 3))
except BaseException as ex:
 if isinstance(ex,SystemExit):raise
 e['stage']='ToolGap/failure; no automatic retry';e['error']=repr(ex);save();raise

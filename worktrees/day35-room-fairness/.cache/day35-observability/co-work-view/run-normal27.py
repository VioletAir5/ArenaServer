from pathlib import Path
import subprocess,json,hashlib,time,os,re,shlex,traceback,signal
import xml.etree.ElementTree as ET
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');b=r/'build'
o=Path((r/'.cache/day35-observability/co-work-view/active-normal-path.txt').read_text().strip())
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
e=json.loads((o/'build-launch.json').read_text());e.update(state='POSTBUILD_PREFLIGHT',forced=False)
save=lambda:(o/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
fd=lambda:len(list(Path('/proc/self/fd').iterdir()))
threads=lambda:len(list(Path('/proc/self/task').iterdir()))
def groupgone(pid):
 try:os.killpg(pid,0);return False
 except ProcessLookupError:return True

def source_snapshot():
 return {p:sha(r/p) for p in json.loads((o/'before-source.json').read_text())}

def compilations():
 rows=[]
 for line in (o/'build.log').read_text().splitlines():
  try:a=shlex.split(line)
  except ValueError:continue
  if '-c' not in a or '-o' not in a:continue
  cwd=Path(a[1]) if len(a)>2 and a[0]=='cd' else b
  resolve=lambda x:Path(x) if Path(x).is_absolute() else (cwd/x).resolve()
  src=resolve(a[a.index('-c')+1]);obj=resolve(a[a.index('-o')+1])
  if not src.is_file() or not obj.is_file():continue
  dep=resolve(a[a.index('-MF')+1]) if '-MF' in a else Path(str(obj)+'.d')
  rows.append(dict(source=str(src),source_sha256=sha(src),object=str(obj),object_sha256=sha(obj),dep=str(dep),argv=a))
 return rows

def closure():
 binary=b/'tests/lobby/arena_lobby_room_coordinator_tests';link=binary.parent/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt'
 files={binary,link,b/'CMakeCache.txt'};objdirs={binary.parent/'CMakeFiles/arena_lobby_room_coordinator_tests.dir'}
 for item in shlex.split(link.read_text()):
  if item.endswith('.a') or '.so' in item:
   p=Path(item) if Path(item).is_absolute() else (binary.parent/item).resolve()
   if p.is_file():
    files.add(p.resolve())
    if p.suffix=='.a':objdirs.add(p.parent/'CMakeFiles'/p.name.removeprefix('lib').removesuffix('.a').__add__('.dir'))
 deps={};objects={}
 for d in objdirs:
  if not d.is_dir():continue
  for p in d.rglob('*.o'):objects[str(p)]=sha(p)
  for p in d.rglob('*.o.d'):
   files.add(p)
   body=p.read_text().replace('\\\n',' ').split(':',1)[1]
   for n in shlex.split(body):
    q=Path(n) if Path(n).is_absolute() else (b/n).resolve()
    if q.is_file():deps[str(q.resolve())]=sha(q)
 ldd=subprocess.check_output(['ldd',str(binary)],text=True)
 (o/'ldd.log').write_text(ldd)
 for n in re.findall(r'(/[^\s()]+)',ldd):
  p=Path(n)
  if p.is_file():files.add(p.resolve())
 return dict(files={str(p):sha(p) for p in sorted(files)},objects=objects,actual_dep_inputs=deps)

try:
 e['fd_before']=fd();e['threads_before']=threads()
 assert not Path('/proc',str(e['pid'])).exists()
 e['build_pid_gone']=True;e['build_group_gone']=groupgone(e['pid'])
 e['build_completed_marker']='[100%] Built target arena_lobby_room_coordinator_tests' in (o/'build.log').read_text()
 e['build_returncode']=None;e['build_observer_limit']='Launch wrapper detached before wait; return code not captured. Successful full make target/discovery completion log and actual outputs independently verified; no rebuild/retry.'
 assert e['build_completed_marker'] and e['build_group_gone']
 e['actual_compilations']=compilations()
 for f in ['services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp']:
  rows=[a for a in e['actual_compilations'] if a['source']==str(r/f)];assert len(rows)==1,(f,rows)
  assert rows[0]['source_sha256']==e['sourceManifest']['files'][f]
  assert any('sanitize=undefined' in arg for arg in rows[0]['argv'])
 e['before_tests']=closure()
 assert str(r/'services/lobby/src/RoomJobIndex.h') in e['before_tests']['actual_dep_inputs']
 old=subprocess.check_output(['git','show','HEAD:tests/lobby/RoomCoordinatorTest.cpp'],cwd=r,text=True)
 current=(r/'tests/lobby/RoomCoordinatorTest.cpp').read_text();pattern=r'\bTEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)'
 oldnames=['.'.join(x) for x in re.findall(pattern,old)];assert len(oldnames)==24
 oldstart=old.index('TEST(');newstart=current.index('TEST(')
 e['old24_test_bodies_byte_identical']=current[newstart:].startswith(old[oldstart:].rstrip());assert e['old24_test_bodies_byte_identical']
 inv=subprocess.check_output(['ctest','--test-dir',str(b),'--show-only=json-v1'],cwd=r,text=True);(o/'inventory.json').write_text(inv)
 binary=str(b/'tests/lobby/arena_lobby_room_coordinator_tests')
 names=[t['name'] for t in json.loads(inv)['tests'] if t.get('command') and t['command'][0]==binary]
 assert len(names)==27 and len(set(names))==27 and set(oldnames)<=set(names),names
 assert set(names)-set(oldnames)==set(e['sourceManifest']['new_tests'])
 e['selected']=names;e['old24']=oldnames
 e['source_before_ctest_matches_prebuild']=source_snapshot()==json.loads((o/'before-source.json').read_text());assert e['source_before_ctest_matches_prebuild']
 args=['ctest','--test-dir',str(b),'--parallel','1','--output-on-failure','--no-tests=error','--output-junit',str(o/'junit.xml'),'-R','^('+'|'.join(re.escape(n) for n in names)+')$']
 env=os.environ.copy();env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1'
 e['ctest_argv']=args;e['UBSAN_OPTIONS']=env['UBSAN_OPTIONS'];start=time.monotonic()
 with (o/'ctest.log').open('w') as log:
  p=subprocess.Popen(args,cwd=r,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);e['ctest_pid']=p.pid;e['state']='CTEST_STARTED';save();print(json.dumps({'stage':'CTEST_LIVE','pid':p.pid,'out':str(o)}),flush=True)
  try:rc=p.wait(timeout=180)
  except subprocess.TimeoutExpired:
   e['forced']=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:
    os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
 e['ctest_rc']=rc;e['ctest_seconds']=time.monotonic()-start;e['ctest_pid_gone']=not Path('/proc',str(p.pid)).exists();e['ctest_group_gone']=groupgone(p.pid)
 cases=ET.parse(o/'junit.xml').getroot().findall('.//testcase');assert len(cases)==27 and {x.attrib['name'] for x in cases}==set(names)
 bad=[x.attrib['name'] for x in cases if x.find('failure') is not None or x.find('error') is not None];skip=[x.attrib['name'] for x in cases if x.find('skipped') is not None]
 e['junit']=dict(total=len(cases),passed=len(cases)-len(bad)-len(skip),failed=bad,skipped=skip)
 e['after_tests']=closure();e['artifacts_stable']=e['before_tests']==e['after_tests'];e['source_after']=source_snapshot();e['source_stable']=e['source_after']==json.loads((o/'before-source.json').read_text())
 living=[]
 for q in Path('/proc').iterdir():
  if not q.name.isdigit():continue
  try:
   if str((q/'exe').resolve())==binary:living.append(int(q.name))
  except OSError:pass
 e['target_elf_pids_after']=living;e['fd_after']=fd();e['threads_after']=threads()
 assert rc==0 and not bad and not skip and not e['forced'] and e['artifacts_stable'] and e['source_stable'] and e['ctest_pid_gone'] and e['ctest_group_gone'] and not living
 assert e['fd_before']==e['fd_after'] and e['threads_before']==e['threads_after']
 e['state']='COORDINATOR27_GREEN'
except Exception as exc:
 e['state']='FAILED_NO_RETRY';e['error']=repr(exc);(o/'error.log').write_text(traceback.format_exc())
finally:
 save();print(json.dumps({'out':str(o),'state':e['state'],'junit':e.get('junit'),'error':e.get('error'),'artifacts_stable':e.get('artifacts_stable'),'source_stable':e.get('source_stable')}),flush=True)
 if e['state']!='COORDINATOR27_GREEN':raise SystemExit(1)

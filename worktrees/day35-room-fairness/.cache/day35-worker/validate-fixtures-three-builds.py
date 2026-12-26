from pathlib import Path
import subprocess,os,json,time,hashlib,shlex,signal,xml.etree.ElementTree as ET
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');out=root/'.cache/day35-worker'/('fixture-final-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir();sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();gtest=Path('/home/wzt/ArenaServer/build/_deps/googletest-src')
files=[root/p for p in subprocess.check_output(['git','ls-files'],cwd=root,text=True).splitlines() if (root/p).is_file()];files += [p for p in gtest.rglob('*') if p.is_file() and p.suffix in ('.h','.hpp','.cc','.cpp','.c')];pre={str(p.resolve()):sha(p) for p in files};base={'source_root':str(root),'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'changed_files':subprocess.check_output(['git','diff','--name-only'],cwd=root,text=True).splitlines(),'test_source_sha256':sha(root/'tests/room/RoomWorkerTest.cpp'),'pre_source_hashes':pre,'scope':'registered27RoomWorker cases; normal existing CMake target and fresh-instrumented ASan/TSan transitive target closures; no override libraries','old_failed_tsan_report_preserved':str(root/'.cache/day35-worker/tsan-20261104-180649/test-evidence.json'),'results':[]}
(out/'pre-run.json').write_text(json.dumps(base,indent=2)+'\n');assert base['changed_files']==['tests/room/RoomWorkerTest.cpp']
def invoke(args,cwd,env,logfile,guard):
 start=time.monotonic();forced=False
 with logfile.open('w') as log:
  proc=subprocess.Popen(args,cwd=cwd,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);print(json.dumps({'stage':logfile.stem,'pid':proc.pid,'guard':guard,'args':args,'out':str(logfile.parent)}),flush=True)
  try:rc=proc.wait(timeout=guard)
  except subprocess.TimeoutExpired:
   forced=True;os.killpg(proc.pid,signal.SIGTERM)
   try:proc.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
   rc=124
 return {'args':args,'pid':proc.pid,'exit':rc,'forced':forced,'pid_gone':not Path('/proc/'+str(proc.pid)).exists(),'elapsed':time.monotonic()-start}
def audit(build,kind,where):
 linkfile=build/'tests/room/CMakeFiles/arena_room_worker_tests.dir/link.txt';link=shlex.split(linkfile.read_text());libs=[];prefixes=[(build/'tests/room/CMakeFiles/arena_room_worker_tests.dir').resolve()]
 for arg in link:
  p=Path(arg)
  if not p.is_absolute():p=build/'tests/room'/p
  if not p.is_file() or not(p.suffix in ('.a','.so') or '.so.' in p.name):continue
  p=p.resolve();libs.append({'file':str(p),'sha256':sha(p),'inside_build':p.is_relative_to(build)})
  if p.suffix=='.a':
   assert p.is_relative_to(build),('foreign static library',str(p))
   target=p.stem.removeprefix('lib');dirs=list(build.rglob(target+'.dir'));assert len(dirs)==1,(target,dirs);prefixes.append(dirs[0].resolve())
 entries=json.loads((build/'compile_commands.json').read_text());actual=[];deps=set();missing=[]
 for entry in entries:
  args=shlex.split(entry['command']);obj=(Path(entry['directory'])/args[args.index('-o')+1]).resolve()
  if not any(obj.is_relative_to(prefix) for prefix in prefixes):continue
  assert obj.is_file(),str(obj)
  source=Path(entry['file']).resolve();dep=Path(str(obj)+'.d');names=[]
  if dep.is_file():names=shlex.split(dep.read_text().replace('\\\n',' ').partition(':')[2])
  else:missing.append(str(dep))
  for name in [str(source)]+names:
   p=Path(name)
   if not p.is_absolute():p=Path(entry['directory'])/p
   if p.is_file():deps.add(p.resolve())
  expected=('-fsanitize=thread' in args and '-fsanitize=undefined' not in args) if kind=='tsan' else ('-fsanitize=address,undefined' in args or ('-fsanitize=address' in args and '-fsanitize=undefined' in args)) if kind=='asan' else (not source.is_relative_to(root) or '-fsanitize=undefined' in args)
  actual.append({'source':str(source),'source_sha256':sha(source),'object':str(obj),'object_sha256':sha(obj),'command':entry['command'],'expected_instrumentation':expected})
 checks={};changed=[];untracked=[];generated=[];external=[]
 for p in sorted(deps):
  key=str(p)
  if key in pre:
   checks[key]=sha(p)
   if checks[key]!=pre[key]:changed.append(key)
  elif p.is_relative_to(build):checks[key]=sha(p);generated.append(key)
  elif p.is_relative_to(root):untracked.append(key)
  else:external.append(key)
 binary=build/'tests/room/arena_room_worker_tests';ldd=subprocess.check_output(['ldd',str(binary)],text=True);(where/'ldd.log').write_text(ldd)
 for line in ldd.splitlines():
  for word in line.split():
   if word.startswith('/') and Path(word).is_file():
    p=Path(word).resolve()
    if not any(row['file']==str(p) for row in libs):libs.append({'file':str(p),'sha256':sha(p),'inside_build':False})
 result={'scope':'only selected Worker executable link closure, excluding unrelated Coordinator/Authority objects','actual_tu_count':len(actual),'translation_units':actual,'project_gtest_generated_actual_dependencies':checks,'generated':generated,'external_headers':external,'changed_actual_sources':changed,'untracked_project_dependencies':untracked,'missing_dependency_files':missing,'libraries':libs,'binary_sha256':sha(binary),'link':link,'cmake_cache_sha256':sha(build/'CMakeCache.txt'),'cmake_cache':(build/'CMakeCache.txt').read_text(),'instrumentation_valid':all(p['expected_instrumentation'] for p in actual),'source_stable_since_pre':not(changed or untracked or missing),'runtime_present':('libtsan' in ldd and 'libubsan' not in ldd) if kind=='tsan' else ('libasan' in ldd and 'libubsan' in ldd) if kind=='asan' else 'libubsan' in ldd,'external_boundary':'prebuilt system shared libraries not rebuilt/instrumented'}
 (where/'scope-audit.json').write_text(json.dumps(result,indent=2)+'\n');assert actual and result['instrumentation_valid'] and result['source_stable_since_pre'] and result['runtime_present'];return result,binary
for kind,name in [('normal','build'),('asan','build-asan'),('tsan','build-tsan')]:
 where=out/kind;where.mkdir();build=root/name;env=os.environ.copy()
 for key in ['ASAN_OPTIONS','UBSAN_OPTIONS','TSAN_OPTIONS','LSAN_OPTIONS','LD_PRELOAD']:
  assert key!='LD_PRELOAD' or not env.get(key),'unexpected preload'
  env.pop(key,None)
 if kind=='asan':env.update(ASAN_OPTIONS='detect_leaks=1:halt_on_error=1',UBSAN_OPTIONS='halt_on_error=1:print_stacktrace=1')
 elif kind=='tsan':env['TSAN_OPTIONS']='halt_on_error=1'
 else:env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1'
 row={'kind':kind,'environment':{k:env.get(k) for k in ['ASAN_OPTIONS','UBSAN_OPTIONS','TSAN_OPTIONS','LSAN_OPTIONS','LD_PRELOAD']}}
 row['build']=invoke(['cmake','--build',str(build),'--target','arena_room_worker_tests','-j2'],root,env,where/'build.log',600)
 if row['build']['exit']:
  base['results'].append(row);(out/'evidence.json').write_text(json.dumps(base,indent=2)+'\n');raise SystemExit(1)
 scope,binary=audit(build,kind,where)
 args=['ctest','--test-dir',str(build),'-N','--show-only=json-v1','-R','^RoomWorker[.]'];listed=subprocess.run(args,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=30);(where/'ctest-list.json').write_text(listed.stdout);(where/'ctest-list.stderr').write_text(listed.stderr);assert listed.returncode==0;manifest=json.loads(listed.stdout);names=[t['name'] for t in manifest['tests']];assert len(names)==27 and len(set(names))==27;assert all(not any(p['name']=='DISABLED' and p['value'] for p in t.get('properties',[])) for t in manifest['tests'])
 fd=lambda:len(list(Path('/proc/self/fd').iterdir()));before=fd();cmd=['ctest','--test-dir',str(build),'-R','^RoomWorker[.]','-j1','--no-tests=error','--output-on-failure','--output-junit',str(where/'junit.xml')];row['ctest']=invoke(cmd,root,env,where/'ctest.log',300);after=fd();xml=ET.parse(where/'junit.xml').getroot() if (where/'junit.xml').is_file() else None;cases=list(xml.iter('testcase')) if xml is not None else [];actual=[p.get('name') for p in cases];failed=[p.get('name') for p in cases if p.find('failure') is not None or p.find('error') is not None];skipped=[p.get('name') for p in cases if p.find('skipped') is not None]
 row.update(expected=names,actual=actual,failed=failed,skipped=skipped,missing=sorted(set(names)-set(actual)),unexpected=sorted(set(actual)-set(names)),parent_fd_before=before,parent_fd_after=after,actual_tu_count=scope['actual_tu_count'],sources_stable=all(sha(p)==h for p,h in scope['project_gtest_generated_actual_dependencies'].items()),objects_stable=all(sha(p['object'])==p['object_sha256'] for p in scope['translation_units']),libraries_stable=all(sha(p['file'])==p['sha256'] for p in scope['libraries']),binary_stable=sha(binary)==scope['binary_sha256'])
 row['passed']=row['ctest']['exit']==0 and len(actual)==27 and set(actual)==set(names) and not(failed or skipped or row['missing'] or row['unexpected']) and before==after and row['sources_stable'] and row['objects_stable'] and row['libraries_stable'] and row['binary_stable'] and not row['ctest']['forced'];base['results'].append(row);(where/'evidence.json').write_text(json.dumps(row,indent=2)+'\n');base['passed']=len(base['results'])==3 and all(r.get('passed') for r in base['results']);(out/'evidence.json').write_text(json.dumps(base,indent=2)+'\n');print(json.dumps({'stage':'kind_terminal','kind':kind,'passed':row['passed'],'failed':failed,'seconds':row['ctest']['elapsed'],'actual_tu_count':row['actual_tu_count'],'out':str(out)}),flush=True)
 if not row['passed']:print((where/'ctest.log').read_text()[-18000:]);raise SystemExit(1)
print(json.dumps({'stage':'all_three_terminal','passed':base['passed'],'out':str(out)}),flush=True)
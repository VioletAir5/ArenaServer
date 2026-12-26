from pathlib import Path
import subprocess,os,json,time,hashlib,shlex,sys
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');build=root/'build-asan';out=root/'.cache/day35-worker'/('asan-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
gtest=Path('/home/wzt/ArenaServer/build/_deps/googletest-src')
files=[root/p for p in subprocess.check_output(['git','ls-files'],cwd=root,text=True).splitlines() if (root/p).is_file()]
files += [p for p in gtest.rglob('*') if p.is_file() and p.suffix in ('.h','.hpp','.cc','.cpp','.c')]
pre={str(p.resolve()):sha(p) for p in files}
record={'kind':'ASan+UBSan','test_scope':'all registered RoomWorker cases; native C++ target and its full freshly instrumented project transitive dependency graph','source_root':str(root),'build_root':str(build),'output':str(out),'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'commands':[],'pre_hashes':pre,'source_scope_excludes_uncompiled_parallel_authority_changes':True,'external_boundary':'system prebuilt dynamic libraries are not rebuilt/instrumented; record exact ldd dependencies and SHAs','passed':False,'ctest_not_started':True}
env=os.environ.copy();env['ASAN_OPTIONS']='detect_leaks=1:halt_on_error=1';env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1';record['sanitizer_environment']={k:env.get(k) for k in ['ASAN_OPTIONS','UBSAN_OPTIONS','TSAN_OPTIONS','LD_PRELOAD']}
if env.get('LD_PRELOAD'):raise RuntimeError('unexpected inherited LD_PRELOAD; refusing silent sanitizer preload changes')
configure=['cmake','--preset','gcc15-asan','-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST='+str(gtest)]
for line in (root/'build/CMakeCache.txt').read_text().splitlines():
 if line.startswith('ARENA_') and '=' in line and ':' in line.split('=',1)[0]:
  lhs,value=line.split('=',1);name=lhs.split(':',1)[0]
  if name in ['ARENA_ENABLE_POSTGRES_TESTS','ARENA_ENABLE_RPC_TESTS','ARENA_ENABLE_REDIS_TESTS','ARENA_POSTGRES_BIN','ARENA_POSTGRES_SHARE','ARENA_POSTGRES_TEST_PYTHON','ARENA_RUNTIME_TEST_PYTHON'] and value:configure.append('-D'+name+'='+value)
(out/'pre-run.json').write_text(json.dumps(record,indent=2)+'\n')
print(json.dumps({'stage':'configure','evidence':str(out),'pid':os.getpid(),'build_guard_seconds':1800}),flush=True)
for label,cmd,guard in [('configure',configure,120),('build',['cmake','--build',str(build),'--target','arena_room_worker_tests','-j2'],1800)]:
 start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  process=subprocess.Popen(cmd,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  print(json.dumps({'stage':label,'pid':process.pid,'guard_seconds':guard,'command':cmd}),flush=True)
  try:rc=process.wait(timeout=guard)
  except subprocess.TimeoutExpired:
   import signal
   os.killpg(process.pid,signal.SIGTERM)
   try:process.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait()
   rc=124
 record['commands'].append({'label':label,'args':cmd,'exit':rc,'elapsed_monotonic_seconds':time.monotonic()-start,'pid':process.pid,'pid_gone':not Path('/proc/'+str(process.pid)).exists()})
 (out/'build-evidence.json').write_text(json.dumps(record,indent=2)+'\n')
 if rc:
  print((out/(label+'.log')).read_text()[-10000:]);print(json.dumps({'stage':label+' failed','exit':rc,'evidence':str(out)}),flush=True);raise SystemExit(rc)
print(json.dumps({'stage':'build_complete_waiting_for_test_slot','evidence':str(out),'build':str(build)}),flush=True)
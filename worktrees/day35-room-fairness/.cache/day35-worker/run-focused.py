from pathlib import Path
import subprocess,shlex,json,hashlib,time
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');old=root.parent/'day34-room-owner';cache=root/'.cache/day35-worker'
mode=__import__('sys').argv[1];out=cache/(mode+'-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
flags=(old/'build/tests/room/CMakeFiles/arena_room_worker_tests.dir/flags.make').read_text();opts={}
for line in flags.splitlines():
 if ' = ' in line:
  k,v=line.split(' = ',1);opts[k]=shlex.split(v)
includes=[a.replace(str(old),str(root)) if str(old) in a and '/build/' not in a else a for a in opts['CXX_INCLUDES']]
compilebase=['/usr/bin/g++-15']+opts['CXX_DEFINES']+includes+opts['CXX_FLAGS']
oldbuild=old/'build/tests/room';link=shlex.split((oldbuild/'CMakeFiles/arena_room_worker_tests.dir/link.txt').read_text());link[link.index('-o')+1]=str(out/'worker-tests');link[link.index('CMakeFiles/arena_room_worker_tests.dir/RoomWorkerTest.cpp.o')]=str(out/'test.o')
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
evidence={'mode':mode,'source':{},'libraries':{},'commands':[],'scope':'focused real worker RPC tests; explicit Day35 test and worker TU overrides, otherwise original Day34 accepted static libraries'}
for arg in link:
 if arg.endswith(('.a','.so')) and (oldbuild/arg).is_file():evidence['libraries'][str((oldbuild/arg).resolve())]=sha((oldbuild/arg).resolve())
commands=[('test-compile',compilebase+['-c',str(root/'tests/room/RoomWorkerTest.cpp'),'-o',str(out/'test.o')])]
if mode in ('green','red-fair'):
 commands.append(('worker-compile',compilebase+['-c',str(root/'services/room/worker/src/RoomWorker.cpp'),'-o',str(out/'worker.o')]))
 link[link.index('../../services/room/worker/libarena_room_worker.a')]=str(out/'worker.o')
for name in ['tests/room/RoomWorkerTest.cpp','services/room/worker/src/RoomWorker.cpp','services/room/worker/include/room/RoomWorker.h']:
 evidence['source'][name]=sha(root/name);(out/Path(name).name).write_bytes((root/name).read_bytes())
link.insert(1,'-Wl,--wrap=_ZN7service4room11RoomRuntime4stepERKNS0_12RuntimeImageERKNS0_13RuntimeCutoffE')
link[1:1]=['-rdynamic','-Wl,--wrap=_Znwm']
commands.append(('link',link))
for label,cmd in commands:
 with (out/(label+'.log')).open('w') as f:r=subprocess.run(cmd,cwd=oldbuild,stdout=f,stderr=subprocess.STDOUT,timeout=180)
 evidence['commands'].append({'label':label,'command':cmd,'rc':r.returncode})
 if r.returncode:
  (out/'evidence.json').write_text(json.dumps(evidence,indent=2));print((out/(label+'.log')).read_text()[-12000:]);raise SystemExit(r.returncode)
cmd=[str(out/'worker-tests'),'--gtest_filter=RoomWorker.FailedReadyRingAllocationStillFinishesQuiescentShutdown'] if mode in ('red','red-fair') else [str(out/'worker-tests')]
with (out/'tests.log').open('w') as f:r=subprocess.run(cmd,cwd=root,stdout=f,stderr=subprocess.STDOUT,timeout=120)
evidence['test_rc']=r.returncode;evidence['test_command']=cmd;evidence['source_stable']=all(sha(root/p)==v for p,v in evidence['source'].items());evidence['libraries_stable']=all(sha(Path(p))==v for p,v in evidence['libraries'].items());(out/'evidence.json').write_text(json.dumps(evidence,indent=2));print(str(out));print((out/'tests.log').read_text()[-9000:])
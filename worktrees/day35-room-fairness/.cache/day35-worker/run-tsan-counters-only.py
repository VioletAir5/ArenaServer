from pathlib import Path
import subprocess,json,hashlib,os,time,signal
base=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-worker/tsan-diagnostic-20261104-182542');out=base.parent/('tsan-counters-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir();old=json.loads((base/'evidence.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();assert all(sha(p)==v for p,v in old['libraries'].items())
source=out/'RoomWorkerDiagnostic.cpp';source.write_text((base/'RoomWorkerDiagnostic.cpp').read_text().replace('#include <sys/prctl.h>','').replace('    ::prctl(PR_SET_PTRACER,PR_SET_PTRACER_ANY,0,0,0);',''))
obj=out/'diagnostic.o';binary=out/'worker-diagnostic';report={'scope':'unscored cache-only diagnostic of2failedcases; all product sources/libraries unchanged; no ptrace/gdb/hold','commands':[],'source_sha256':sha(source),'libraries':old['libraries']}
for i,label in enumerate(['compile','link']):
 cmd=list(old['commands'][i]['args']);cmd=[str(source) if x==str(base/'RoomWorkerDiagnostic.cpp') else str(obj) if x==str(base/'diagnostic.o') else str(binary) if x==str(base/'worker-diagnostic') else x for x in cmd]
 cwd=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness') if i==0 else Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/build-tsan/tests/room')
 with (out/(label+'.log')).open('w') as log:
  proc=subprocess.Popen(cmd,cwd=cwd,stdout=log,stderr=subprocess.STDOUT);print(json.dumps({'stage':label,'pid':proc.pid,'out':str(out),'guard':120}),flush=True);rc=proc.wait(timeout=120)
 report['commands'].append({'label':label,'args':cmd,'exit':rc})
 if rc:(out/'evidence.json').write_text(json.dumps(report,indent=2));raise SystemExit(rc)
env=os.environ.copy();env['TSAN_OPTIONS']='halt_on_error=1';env.pop('ARENA_DIAG_THREAD_HOLD',None);report['cases']=[]
for case,label in [('RoomWorker.DestroyWithQueuedAndComputingJobsJoinsRealThreads','destroy'),('RoomWorker.FailedReadyRingAllocationStillFinishesQuiescentShutdown','flood')]:
 cmd=[str(binary),'--gtest_filter='+case]
 with (out/(label+'.log')).open('w') as log:
  proc=subprocess.Popen(cmd,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);print(json.dumps({'stage':'counter_diagnostic','pid':proc.pid,'case':case,'guard':30}),flush=True)
  try:rc=proc.wait(timeout=30)
  except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGTERM);proc.wait(timeout=5);rc=124
 report['cases'].append({'name':case,'args':cmd,'exit':rc,'pid':proc.pid,'pid_gone':not Path('/proc/'+str(proc.pid)).exists()});print((out/(label+'.log')).read_text(),flush=True)
report['product_libraries_stable']=all(sha(p)==v for p,v in old['libraries'].items());report['binary_sha256']=sha(binary);(out/'evidence.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({'stage':'terminal','out':str(out),'libraries_stable':report['product_libraries_stable']}),flush=True)
from pathlib import Path
import subprocess,json,hashlib,os,time,sys,signal
out=Path(sys.argv[1]);meta=json.loads((out/'evidence.json').read_text());binary=out/'worker-diagnostic';sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();assert sha(binary)==meta['binary_sha'];assert all(sha(p)==v for p,v in meta['libraries'].items())
env=os.environ.copy();env['TSAN_OPTIONS']='halt_on_error=1';env['ARENA_DIAG_THREAD_HOLD']='1';results=[]
for case,label in [('RoomWorker.DestroyWithQueuedAndComputingJobsJoinsRealThreads','destroy'),('RoomWorker.FailedReadyRingAllocationStillFinishesQuiescentShutdown','flood')]:
 logfile=out/(label+'.log');cmd=[str(binary),'--gtest_filter='+case];start=time.monotonic();gdb=None
 with logfile.open('w') as log:
  child=subprocess.Popen(cmd,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);print(json.dumps({'stage':'diagnostic_running','pid':child.pid,'case':case,'guard_seconds':60}),flush=True)
  while child.poll() is None:
   text=logfile.read_text()
   if label=='destroy' and '[DIAG-TSAN] HOLD pid=' in text and gdb is None:
    cmdline=Path('/proc/'+str(child.pid)+'/cmdline').read_bytes().split(b'\0')[0].decode();assert cmdline==str(binary)
    args=['gdb','-batch','-ex','set pagination off','-ex','thread apply all bt','-ex','detach','-p',str(child.pid)]
    with (out/'destroy-thread-stacks.log').open('w') as capture:
     probe=subprocess.run(args,stdout=capture,stderr=subprocess.STDOUT,timeout=25)
    gdb={'args':args,'exit':probe.returncode}
   if time.monotonic()-start>60:
    os.killpg(child.pid,signal.SIGTERM)
    try:child.wait(timeout=5)
    except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
    break
   time.sleep(.05)
  rc=child.wait()
 results.append({'case':case,'args':cmd,'exit':rc,'elapsed':time.monotonic()-start,'pid':child.pid,'pid_gone':not Path('/proc/'+str(child.pid)).exists(),'gdb':gdb,'log':str(logfile)})
 print(logfile.read_text()[-12000:],flush=True)
report={'scope':'explicitly unscored diagnostic TU; original formal TSan25/27 remains failed','results':results,'product_libraries_unchanged':all(sha(p)==v for p,v in meta['libraries'].items()),'diagnostic_binary_stable':sha(binary)==meta['binary_sha'],'sanitizer_options':env['TSAN_OPTIONS'],'no_runtime_options_relaxed':True}
(out/'diagnostic-results.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2),flush=True)
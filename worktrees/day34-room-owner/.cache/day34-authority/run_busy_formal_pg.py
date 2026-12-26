from pathlib import Path
from types import SimpleNamespace
import asyncio,hashlib,json,os,sys,time
root=Path.cwd(); sys.path[:0]=[str(root),str(root/'tests/storage')]
from StorageRpcTest import Acceptance
from StorageMigrationTest import Cluster
out=root/'.cache/day34-storage';out.mkdir(exist_ok=True); tag='busy-formal-'+time.strftime('%Y%m%d-%H%M%S'); report=out/(tag+'.json')
args=SimpleNamespace(repository_root=root,descriptor=root/'build/shared/generated/rpc.desc',pg_bin=Path('/home/wzt/ArenaServer/.cache/postgresql14/root/usr/lib/postgresql/14/bin'),pg_share=Path('/home/wzt/ArenaServer/.cache/postgresql14/root/usr/share/postgresql/14'),pg_lib=None,native_probe=None,report=report)
cluster=Cluster(args); test=Acceptance(args,cluster); paths=['services/storage/server.py','services/storage/worker.py','tests/storage/StorageRpcTest.py']; test.report['source_before']={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in paths}; test.report['parent_fd_before']=len(os.listdir('/proc/self/fd')); start=time.monotonic(); status=1
try:
 cluster.start();test.setup();test.report['owned_storage_pid']=test.process.pid;asyncio.run(test.case('runtime_readiness_uses_one_actual_probe_without_business_starvation',test.busy_probe_preserves_bounded_observation));test.report['passed']=True;status=0
except BaseException as error:
 test.report['error_type']=type(error).__name__;test.report['error']=str(error)
finally:
 try:test.stop()
 finally:
  test.report['service_shutdowns']=test.log;cluster.close();test.report['cluster_cleaned']=not cluster.root.exists();test.report['parent_fd_after']=len(os.listdir('/proc/self/fd'));test.report['source_after']={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in paths};test.report['source_stable']=test.report['source_before']==test.report['source_after'];test.report['elapsed_seconds']=time.monotonic()-start;report.write_text(json.dumps(test.report,indent=2)+'\n')
print(json.dumps({'report':str(report.relative_to(root)),'passed':test.report['passed'],'error':test.report.get('error'),'facts':test.report.get('busy_probe'),'source_stable':test.report['source_stable'],'fd':[test.report['parent_fd_before'],test.report['parent_fd_after']]},indent=2));sys.exit(status)
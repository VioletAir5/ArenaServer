from pathlib import Path
from types import SimpleNamespace
import asyncio,hashlib,json,os,sys,time
root=Path.cwd(); sys.path[:0]=[str(root),str(root/'tests/storage')]
from StorageRpcTest import Acceptance as BaseAcceptance
class Acceptance(BaseAcceptance):
 async def readiness_probe_isolation(self):
  from shared.runtime.rpc import Server,RpcError,OVERLOADED
  from services.storage.database import Database
  from services.storage.server import StorageService,_RuntimeState
  database=Database(kwargs=dict(host=str(self.cluster.socket),dbname=self.database,user='arena_test',connect_timeout=1,application_name='arena-busy-probe'),max_size=2,max_waiting=2,acquire_timeout=.2)
  service=StorageService(self.protocol,database,max_workers=2);runtime=_RuntimeState(service,None,'diagnostic');service._runtime_readiness=runtime.ready;server=Server(self.protocol,service.handlers,service_token=self.token,max_timeout=1,admission=runtime.admit);runtime.server=server;port=await server.start();client=self.Client(self.protocol,'127.0.0.1',port,service_token=self.token);pending=[];blocker=None;facts=dict(real_postgres=True,max_workers=2,pool_max=2);self.report['readiness_isolation']=facts
  try:
   runtime.start();await self.wait_for(runtime.ready,'initial actual PG probe not ready');healthy_checked_at=runtime._dependency_checked_at;blocker=self.connection();blocker.execute('BEGIN');blocker.execute('LOCK TABLE arena.player IN ACCESS EXCLUSIVE MODE');pending=[asyncio.create_task(client.call('player.get',self.message('PlayerGetRequest',player_id=identity).SerializeToString(),timeout=1,correlation_id='busy-probe-business-'+str(identity))) for identity in (42,43)]
   await self.wait_for(lambda: service.worker.stats['active']==2 and self.query("SELECT count(*) FROM pg_stat_activity WHERE application_name='arena-busy-probe' AND wait_event_type='Lock'")[0][0]==2,'two actual business SQL loans did not reach lock',timeout=1)
   await self.wait_for(lambda:runtime._probe_error==str(OVERLOADED),'periodic probe did not hit actual worker admission',timeout=1)
   facts.update(runtime_ready=runtime.ready(),last_positive_age_ms=(time.monotonic()-healthy_checked_at)*1000,probe_error=runtime._probe_error,probe_age_ms=(time.monotonic()-runtime._dependency_checked_at)*1000,worker=dict(service.worker.stats),actual_sql_blocked=2)
   try:await client.call('health.ready',timeout=1);facts['health_status']='OK'
   except RpcError as error:facts['health_status']=error.status
   blocker.execute('ROLLBACK');blocker.close();blocker=None;replies=await asyncio.gather(*pending);facts['admitted_business_replies']=len(replies)
   require(facts['last_positive_age_ms']<500,'last actual positive result already expired');require(facts['runtime_ready'] and facts['health_status']=='OK','probe admission overload erased a still-fresh healthy result: '+json.dumps(facts,sort_keys=True));return facts
  finally:
   if blocker is not None:blocker.execute('ROLLBACK');blocker.close()
   if pending:await asyncio.gather(*pending,return_exceptions=True)
   runtime.draining=True;await server.close(grace=1);await runtime.close();await service.close();facts.update(final_worker=dict(service.worker.stats),final_pool=dict(database.stats),final_rpc_inflight=server.inflight)
   require(service.worker.stats['active']==database.stats['checked_out']==server.inflight==0 and database.stats['closed'],'busy probe diagnostic leaked physical loans')
from StorageMigrationTest import Cluster,require
out=root/'.cache/day34-storage';out.mkdir(exist_ok=True); tag='busy-probe-'+time.strftime('%Y%m%d-%H%M%S'); report=out/(tag+'.json')
args=SimpleNamespace(repository_root=root,descriptor=root/'build/shared/generated/rpc.desc',pg_bin=Path('/home/wzt/ArenaServer/.cache/postgresql14/root/usr/lib/postgresql/14/bin'),pg_share=Path('/home/wzt/ArenaServer/.cache/postgresql14/root/usr/share/postgresql/14'),pg_lib=None,native_probe=None,report=report)
cluster=Cluster(args); test=Acceptance(args,cluster); paths=['services/storage/server.py','services/storage/worker.py','tests/storage/StorageRpcTest.py']; test.report['source_before']={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in paths}; test.report['parent_fd_before']=len(os.listdir('/proc/self/fd')); start=time.monotonic(); status=1
try:
 cluster.start();test.setup();test.report['owned_storage_pid']=test.process.pid;asyncio.run(test.case('runtime_readiness_uses_one_actual_probe_without_business_starvation',test.readiness_probe_isolation));test.report['passed']=True;status=0
except BaseException as error:
 test.report['error_type']=type(error).__name__;test.report['error']=str(error)
finally:
 try:test.stop()
 finally:
  test.report['service_shutdowns']=test.log;cluster.close();test.report['cluster_cleaned']=not cluster.root.exists();test.report['parent_fd_after']=len(os.listdir('/proc/self/fd'));test.report['source_after']={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in paths};test.report['source_stable']=test.report['source_before']==test.report['source_after'];test.report['elapsed_seconds']=time.monotonic()-start;report.write_text(json.dumps(test.report,indent=2)+'\n')
print(json.dumps({'report':str(report.relative_to(root)),'passed':test.report['passed'],'error':test.report.get('error'),'facts':test.report.get('readiness_isolation'),'source_stable':test.report['source_stable'],'fd':[test.report['parent_fd_before'],test.report['parent_fd_after']]},indent=2));sys.exit(status)
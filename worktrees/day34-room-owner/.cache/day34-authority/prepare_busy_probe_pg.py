from pathlib import Path
root=Path.cwd(); original=(root/'.cache/day34-authority/run_readiness_pg.py').read_text(); marker='from StorageRpcTest import Acceptance\n'; assert marker in original
replacement='''from StorageRpcTest import Acceptance as BaseAcceptance
class Acceptance(BaseAcceptance):
 async def readiness_probe_isolation(self):
  from shared.runtime.rpc import Server,RpcError,OVERLOADED
  from services.storage.database import Database
  from services.storage.server import StorageService,_RuntimeState
  database=Database(kwargs=dict(host=str(self.cluster.socket),dbname=self.database,user='arena_test',connect_timeout=1,application_name='arena-busy-probe'),max_size=2,max_waiting=2,acquire_timeout=.2)
  service=StorageService(self.protocol,database,max_workers=2);runtime=_RuntimeState(service,None,'diagnostic');service._runtime_readiness=runtime.ready;server=Server(self.protocol,service.handlers,service_token=self.token,max_timeout=1,admission=runtime.admit);runtime.server=server;port=await server.start();client=self.Client(self.protocol,'127.0.0.1',port,service_token=self.token);pending=[];blocker=None;facts=dict(real_postgres=True,max_workers=2,pool_max=2);self.report['readiness_isolation']=facts
  try:
   runtime.start();await self.wait_for(runtime.ready,'initial actual PG probe not ready');blocker=self.connection();blocker.execute('BEGIN');blocker.execute('LOCK TABLE arena.account IN ACCESS EXCLUSIVE MODE');pending=[asyncio.create_task(client.call('account.find',self.message('FindAccountRequest',account_name=name).SerializeToString(),timeout=1,correlation_id='busy-probe-business-'+name)) for name in ('alice','bob')]
   await self.wait_for(lambda: service.worker.stats['active']==2 and self.query("SELECT count(*) FROM pg_stat_activity WHERE application_name='arena-busy-probe' AND wait_event_type='Lock'")[0][0]==2,'two actual business SQL loans did not reach lock',timeout=1)
   await self.wait_for(lambda:runtime._probe_error==str(OVERLOADED),'periodic probe did not hit actual worker admission',timeout=1)
   facts.update(runtime_ready=runtime.ready(),probe_error=runtime._probe_error,probe_age_ms=(time.monotonic()-runtime._dependency_checked_at)*1000,worker=dict(service.worker.stats),actual_sql_blocked=2)
   try:await client.call('health.ready',timeout=1);facts['health_status']='OK'
   except RpcError as error:facts['health_status']=error.status
   blocker.execute('ROLLBACK');blocker.close();blocker=None;replies=await asyncio.gather(*pending);facts['admitted_business_replies']=len(replies)
   require(facts['runtime_ready'] and facts['health_status']=='OK','probe admission overload erased a still-fresh healthy result: '+json.dumps(facts,sort_keys=True));return facts
  finally:
   if blocker is not None:blocker.execute('ROLLBACK');blocker.close()
   if pending:await asyncio.gather(*pending,return_exceptions=True)
   runtime.draining=True;await server.close(grace=1);await runtime.close();await service.close();facts.update(final_worker=dict(service.worker.stats),final_pool=dict(database.stats),final_rpc_inflight=server.inflight)
   require(service.worker.stats['active']==database.stats['checked_out']==server.inflight==0 and database.stats['closed'],'busy probe diagnostic leaked physical loans')
'''
original=original.replace(marker,replacement,1).replace("tag='readiness-'+","tag='busy-probe-'+",1);(root/'.cache/day34-authority/run_busy_probe_pg.py').write_text(original)
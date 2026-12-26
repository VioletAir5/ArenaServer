from pathlib import Path
root=Path('/home/wzt/ArenaServer')
p=root/'tests/storage/StorageRpcTest.py'
s=p.read_text()
method='''    async def pump_close_cancellation(self):
        from shared.runtime.rpc import Context
        from services.storage.database import Database
        from services.storage.server import StorageService
        database = Database(kwargs=dict(host=str(self.cluster.socket),dbname=self.database,
            user="arena_test",port=5432,connect_timeout=1,
            application_name="arena-pump-cancel-close"),max_size=1,max_waiting=1)
        service = StorageService(self.protocol,database,max_workers=1,publish=True)
        closing = None
        trigger_installed = False
        try:
            first,last = await service.worker.run(lambda work:work.ids.reserve(1),
                Context(71,"pump-close-reserve",time.monotonic()+2,""))
            response = await service._save(self.message("SaveResultRequest",match=self.result(first)),
                Context(72,"pump-close-save",time.monotonic()+2,""))
            event = response.settlement.event_id
            self.query("CREATE FUNCTION arena.rpc_cancel_close_consumer() RETURNS trigger LANGUAGE plpgsql AS "
                "$body$ BEGIN PERFORM pg_sleep(0.15); RETURN NEW; END $body$")
            self.query("CREATE TRIGGER rpc_cancel_close_consumer BEFORE INSERT ON arena.consumer_receipt "
                "FOR EACH ROW EXECUTE FUNCTION arena.rpc_cancel_close_consumer()")
            trigger_installed = True
            service.start()
            await self.wait_for(lambda:self.query("SELECT count(*) FROM pg_stat_activity "
                "WHERE datname=current_database() AND application_name='arena-pump-cancel-close' "
                "AND state='active' AND query LIKE 'INSERT INTO arena.consumer_receipt(consumer,event_id,payload_hash)%'")[0][0],
                "local publisher did not enter its actual PostgreSQL consume barrier")
            closing = asyncio.create_task(service.close())
            await asyncio.sleep(.005)
            closing.cancel()
            await asyncio.sleep(.005)
            require(not closing.done(),"cancelled close returned before its actual SQL publisher joined")
            require(not database.stats["closed"],"cancelled close closed the pool while SQL was running")
            closing.cancel()
            await asyncio.wait_for(asyncio.shield(closing),1.5)
            require(service.publisher.stats["closed"] and not service.publisher.stats["active"]
                    and database.stats["closed"] and database.stats["checked_out"]==0,
                    "cancelled publisher close leaked its worker or pool")
            require(self.query("SELECT state FROM arena.outbox WHERE event_id=%s",(event,))[0][0]=="published",
                    "cancelled close abandoned the actual in-flight acknowledgement")
            require(self.query("SELECT count(*) FROM arena.consumer_receipt "
                "WHERE consumer='reward_audit' AND event_id=%s",(event,))[0][0]==1,
                "cancelled close lost or duplicated its consumer receipt")
            return dict(actual_inflight_sql=True,close_cancel_requests=2,published=True,
                worker_joined=True,pool_closed=True,checked_out=database.stats["checked_out"])
        finally:
            if not database.stats["closed"]:
                await service.close()
            if closing is not None:
                await asyncio.gather(closing,return_exceptions=True)
            if trigger_installed:
                self.query("DROP TRIGGER rpc_cancel_close_consumer ON arena.consumer_receipt")
                self.query("DROP FUNCTION arena.rpc_cancel_close_consumer()")

'''
assert '    async def pump_close_cancellation' not in s
s=s.replace('    async def runtime_outbox(self):',method+'    async def runtime_outbox(self):')
# Preserve all existing shutdown/data invariants, then exercise cancelled close.
s=s.replace('''        return dict(default_off_preserved=True, pending_drained=pending,''', '''        cancelled_close = await self.pump_close_cancellation()
        return dict(default_off_preserved=True, pending_drained=pending,
            cancelled_close=cancelled_close,''')
# Keep causal failure facts even when the final happy-path report is not reached.
s=s.replace('''            cluster.close()
            test.report["cluster_cleaned"]''','''            test.report["service_shutdowns"] = test.log
            if not test.report["passed"] and cluster.log.exists():
                test.report["server_log_tail"] = cluster.log.read_text(errors="replace")[-8000:]
            cluster.close()
            test.report["cluster_cleaned"]''')
s=s.replace('''        self.report = dict(passed=False, cases=[])''','''        self.report = dict(passed=False,cases=[],clock_fixture=dict(
            common_civil_origin=bool(os.environ.get("ARENA_TEST_CLOCK_REALTIME_NS")),
            inherited_monotonic_origin=bool(os.environ.get("ARENA_TEST_CLOCK_MONOTONIC_NS"))))''')
p.write_text(s)
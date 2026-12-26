from pathlib import Path
p=Path('.cache/day34-authority/apply_busy_probe_fix.py')
p.write_text(r'''from pathlib import Path
p=Path('services/storage/server.py');s=p.read_text();s=s.replace('''+"'''"+'''            healthy = False
            try:'''+"'''"+''','''+"'''"+'''            healthy = False
            publish_result = True
            try:'''+"'''"+''',1);s=s.replace('''+"'''"+'''                self._probe_error = error.category if isinstance(error,StorageError) else str(error.status)
            except Exception:'''+"'''"+''','''+"'''"+'''                self._probe_error = error.category if isinstance(error,StorageError) else str(error.status)
                # Full local admission did not observe a database failure.
                # Keep the last observation's original version and hard expiry.
                publish_result = not (isinstance(error,RpcError) and error.status == OVERLOADED)
            except Exception:'''+"'''"+''',1);s=s.replace('''+"'''"+'''            if version == self.version():
                self._dependency,self._dependency_version = healthy,version'''+"'''"+''','''+"'''"+'''            if publish_result and version == self.version():
                self._dependency,self._dependency_version = healthy,version'''+"'''"+''',1);p.write_text(s)
p=Path('tests/storage/StorageRpcTest.py');s=p.read_text();marker='    async def worker_cancellation(self):';assert marker in s
method='''+"'''"+'''    async def busy_probe_preserves_bounded_observation(self):
        from shared.runtime.rpc import Server, RpcError, OVERLOADED, UNAVAILABLE
        from services.storage.database import Database
        from services.storage.server import StorageService, _RuntimeState
        application = 'arena-busy-probe-regression'
        database = Database(kwargs=dict(host=str(self.cluster.socket), dbname=self.database,
            user='arena_test', connect_timeout=1, application_name=application),
            max_size=2, max_waiting=2, acquire_timeout=.2)
        service = StorageService(self.protocol, database, max_workers=2)
        runtime = _RuntimeState(service, None, 'busy-probe')
        service._runtime_readiness = runtime.ready
        server = Server(self.protocol, service.handlers, service_token=self.token,
            max_timeout=1, admission=runtime.admit)
        runtime.server = server
        port = await server.start()
        client = self.Client(self.protocol, '127.0.0.1', port, service_token=self.token)
        pending, blocker = [], None
        facts = dict(real_postgres=True, max_workers=2, pool_max=2)
        self.report['busy_probe'] = facts
        try:
            runtime.start()
            await self.wait_for(runtime.ready, 'initial actual PG observation failed')
            positive_at = runtime._dependency_checked_at
            blocker = self.connection()
            blocker.execute('BEGIN')
            blocker.execute('LOCK TABLE arena.player IN ACCESS EXCLUSIVE MODE')
            pending = [asyncio.create_task(client.call('player.get',
                self.message('PlayerGetRequest', player_id=identity).SerializeToString(),
                timeout=1, correlation_id='busy-probe-player-'+str(identity))) for identity in (42,43)]
            await self.wait_for(lambda: service.worker.stats['active'] == 2 and self.query(
                "SELECT count(*) FROM pg_stat_activity WHERE application_name=%s "
                "AND wait_event_type='Lock'", (application,))[0][0] == 2,
                'two actual player queries did not reach the SQL lock', timeout=1)
            require(self.query('SELECT account_id FROM arena.account WHERE account_id=1') == [(1,)],
                'the player lock also blocked the actual account health query')
            await self.wait_for(lambda: runtime._probe_error == str(OVERLOADED),
                'periodic probe did not reach bounded worker admission', timeout=1)
            age = time.monotonic()-positive_at
            require(age < .5, 'the last positive observation expired before admission rejection')
            facts.update(last_positive_age_ms=age*1000, rejected_probe=runtime._probe_error,
                worker_during=dict(service.worker.stats), account_health_query_succeeded=True)
            require(runtime.ready(), 'local probe admission erased a still-fresh positive observation')
            require(await client.call('health.ready', timeout=1) == b'', 'fresh readiness changed wire reply')
            require(runtime._dependency_checked_at == positive_at, 'overload renewed the last positive timestamp')
            await self.wait_for(lambda:time.monotonic()-positive_at >= .5,
                'the hard observation expiry was not reached', timeout=1)
            require(not runtime.ready(), 'sustained overload kept a result ready past500ms')
            await self.expect(lambda:client.call('health.ready', timeout=1), UNAVAILABLE)
            require(runtime._dependency_checked_at == positive_at, 'repeated rejection renewed readiness')
            blocker.execute('ROLLBACK'); blocker.close(); blocker = None
            replies = await asyncio.gather(*pending)
            players = [self.protocol.message('arena.storage.PlayerGetReply').FromString(raw).player.player_id
                for raw in replies]
            require(players == [42,43], 'already admitted business did not complete after SQL release')
            await self.wait_for(lambda:runtime.ready() and runtime._dependency_checked_at > positive_at,
                'the same process did not recover with a new real PG observation')
            facts.update(hard_expiry_ms=500, timestamp_not_renewed=True, expired_not_ready=True,
                same_process_recovered=True, admitted_players=players)
            return facts
        finally:
            if blocker is not None:
                blocker.execute('ROLLBACK'); blocker.close()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            runtime.draining = True
            await server.close(grace=1)
            await runtime.close()
            await service.close()
            facts.update(final_worker=dict(service.worker.stats), final_pool=dict(database.stats),
                final_rpc_inflight=server.inflight)
            require(service.worker.stats['active'] == database.stats['checked_out'] == server.inflight == 0
                and database.stats['closed'], 'busy-probe regression retained actual physical loans')

'''+"'''"+'''
s=s.replace(marker,method+marker,1);s=s.replace('''+"'''"+'''            ("bounded_worker_actual_pg_cancellation_and_reuse", self.worker_cancellation),'''+"'''"+''','''+"'''"+'''            ("busy_probe_preserves_original_observation_until_hard_expiry", self.busy_probe_preserves_bounded_observation),
            ("bounded_worker_actual_pg_cancellation_and_reuse", self.worker_cancellation),'''+"'''"+''',1);p.write_text(s)
''')
print(str(p))
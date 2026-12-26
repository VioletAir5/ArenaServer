from pathlib import Path
root=Path('/home/wzt/ArenaServer')
p=root/'tests/storage/RepositoryBoundaryTest.py'
s=p.read_text()
a=s.index('    def serialization_commit_retry(self):')
b=s.index('    def unknown_commit_outcome(self):',a)
part=s[a:b]
part=part.replace('''        setup.close()
        parent = self''', '''        setup.close()
        # This case tests SSI, not host wall-clock behavior. WSL can resync
        # CLOCK_REALTIME backwards during another launcher invocation. Give
        # only these private fixture rows explicit historical audit timestamps.
        historical = datetime(2000,1,1,tzinfo=timezone.utc)
        self.query("UPDATE arena.account SET created_at=%s,updated_at=%s "
                   "WHERE account_id IN (%s,%s)",(historical,historical,left,right))
        parent = self''')
part=part.replace('''                    test_local_commit_delay_us=100000,test_local_commit_siblings=0,''', '''                    fixture_account_timestamps=historical.isoformat(),
                    test_local_commit_delay_us=100000,test_local_commit_siblings=0,''')
s=s[:a]+part+s[b:]
p.write_text(s)
p=root/'tests/storage/DeadlineCancellationTest.py'
s=p.read_text()
s=s.replace("        for name in ('database.py', 'worker.py', 'transactions.py', 'deadlines.py'):", "        for name in ('database.py', 'worker.py', 'transactions.py', 'deadlines.py'):")
anchor="                self.report['source_hashes'][name] = hashlib.sha256(path.read_bytes()).hexdigest()"
s=s.replace(anchor,anchor+"\n        rpc_source = selected/'shared/runtime/rpc.py'\n        self.report['source_hashes']['shared/runtime/rpc.py'] = hashlib.sha256(rpc_source.read_bytes()).hexdigest()")
method='''    async def rpc_to_healthcheck_blackhole(self):
        from shared.runtime.protocol import Protocol
        from shared.runtime.rpc import Client, Server
        from services.storage.server import StorageService
        require(self.args.descriptor is not None, "end-to-end PG RPC case requires the actual descriptor")
        protocol = Protocol(self.args.descriptor)
        token = 'private-day31-rpc-token-'+'x'*40
        proxy = await PgFaultProxy(self.cluster.socket/'.s.PGSQL.5432').start()
        self.proxies.append(proxy)
        database = self.Database(kwargs=dict(host='127.0.0.1',port=proxy.port,
            dbname=self.database,user='arena_test',connect_timeout=1,
            application_name='arena-deadline-proxy',sslmode='disable',gssencmode='disable'),
            max_size=1,max_waiting=1,acquire_timeout=.25)
        self.pools.append(database)
        service = StorageService(protocol,database,max_workers=1)
        server = Server(protocol,service.handlers,service_token=token)
        try:
            # Prime the real pool, not a replacement worker or handler.
            await asyncio.to_thread(database.run,lambda work:work.accounts.get_player(42))
            port = await server.start()
            service.start()
            client = Client(protocol,'127.0.0.1',port,service_token=token)
            proxy.arm('')
            payload = protocol.message('arena.storage.FindAccountRequest')(account_name='alice').SerializeToString()
            deadline = time.monotonic()+.1
            try:
                await client.call('account.find',payload,timeout=.1,
                                  correlation_id='actual-rpc-pg-health-blackhole')
            except self.RpcError as error:
                require(error.status == self.DEADLINE_EXCEEDED,
                        'end-to-end health-check fault returned another error')
            else:
                raise AssertionError('blackholed authenticated account RPC unexpectedly succeeded')
            excess = time.monotonic()-deadline
            require(abs(excess) <= .02, 'end-to-end client deadline error exceeded20ms')
            require(proxy.hit.is_set(), 'actual RPC did not reach the intended PG health check')
            await self.until(lambda: service.worker.stats['active'] == 0
                and database.stats['checked_out'] == 0
                and database.stats.get('requests_waiting',0) == 0
                and proxy.active_cancels == 0 and server.inflight == client.inflight == 0,
                'actual RPC/Storage/SQL chain retained resources beyond100ms',
                max(.0001,deadline+.1-time.monotonic()))
            cleanup_elapsed = time.monotonic()-deadline
            require(cleanup_elapsed <= .1,'actual end-to-end resource cleanup exceeded100ms')
            # New calls traverse the same live production service after the
            # expired request has relinquished its connection and cancellation.
            raw = await client.call('account.find',payload,timeout=1,
                                    correlation_id='actual-rpc-pg-next-borrower')
            reply = protocol.message('arena.storage.FindAccountReply').FromString(raw)
            require(reply.player.player_id == 42 and reply.account.account_id == 1,
                    'old cancellation poisoned a later actual RPC borrower')
            return dict(authenticated_real_rpc=True,production_storage_handler=True,
                deadline_excess_ms=excess*1000,end_to_end_cleanup_ms=cleanup_elapsed*1000,
                rpc_inflight=server.inflight,client_inflight=client.inflight,
                sql_workers=service.worker.stats['active'],checked_out=database.stats['checked_out'],
                cancel_resources=proxy.active_cancels,next_real_rpc_succeeded=True)
        finally:
            await server.close(grace=.1)
            # The service owns the pool; allow an already-started maintenance
            # refill to finish with its dependency loop running before its sync
            # pool close. The request cleanup bound above does not count refill
            # infrastructure as a request-owned SQL loan.
            if not database.stats['closed']:
                await self.until(lambda: database.stats.get('pool_available',0) == 1,
                                 'owned pool refill failed before service shutdown',2)
            await service.close()
            await proxy.close()
            require(service.worker.stats['active'] == database.stats['checked_out'] == 0
                    and database.stats['closed'], 'actual service shutdown retained SQL resources')

'''
assert '    async def rpc_to_healthcheck_blackhole' not in s
s=s.replace('    async def expired(self):',method+'    async def expired(self):')
s=s.replace("            ('query_reply_blackhole', self.blackhole),", "            ('query_reply_blackhole', self.blackhole),\n            ('actual_rpc_storage_healthcheck_blackhole', self.rpc_to_healthcheck_blackhole),")
s=s.replace("        self.report.update(passed=True,", "        require(bool(self.report['cases']), 'requested case does not exist')\n        self.report.update(passed=True,")
s=s.replace("    parser.add_argument('--source-root', type=Path)", "    parser.add_argument('--source-root', type=Path)\n    parser.add_argument('--descriptor',type=Path)")
s=s.replace('''    args.repository_root = args.repository_root.resolve()
    sys.path.insert''','''    args.repository_root = args.repository_root.resolve()
    require(args.descriptor is not None or args.only not in (None,'actual_rpc_storage_healthcheck_blackhole'),
            'full acceptance requires --descriptor; the end-to-end case must not be skipped')
    sys.path.insert''')
p.write_text(s)
p=root/'tests/storage/CMakeLists.txt'
s=p.read_text().replace('''        set(deadline_test_arguments --repository-root "${PROJECT_SOURCE_DIR}"
            --pg-bin''', '''        set(deadline_test_arguments --repository-root "${PROJECT_SOURCE_DIR}"
            --descriptor "${PROJECT_BINARY_DIR}/shared/generated/rpc.desc"
            --pg-bin''')
p.write_text(s)
p=root/'.cache/day31-pg-green.py'
s=p.read_text().replace("'--repository-root',str(root),'--pg-bin'", "'--repository-root',str(root),'--descriptor',str(root/'build/shared/generated/rpc.desc'),'--pg-bin'")
p.write_text(s)
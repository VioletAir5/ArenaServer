from pathlib import Path
p=Path('tests/shared/runtime/ConfigTest.py'); s=p.read_text(); marker='    for test in (explicit_empty_config, cancelled_stop):'; assert marker in s
addition='''    async def readiness_freshness():
        from shared.runtime.config import ConfigSnapshot, ConfigStore
        from shared.runtime.protocol import Protocol
        protocol = Protocol(args.descriptor)
        store = ConfigStore(ConfigSnapshot.parse(protocol, document()))
        state = storage._RuntimeState(None, store, 'node-a')
        now = time.monotonic()
        require(not state.ready(), 'unprobed storage became ready')
        state._dependency, state._dependency_version = True, 1
        require(not state.ready(), 'readiness without a completion timestamp was accepted')
        state._dependency_checked_at = now
        with patch.object(storage.time, 'monotonic', return_value=now+.499):
            require(state.ready(), 'current successful probe expired before500ms')
        with patch.object(storage.time, 'monotonic', return_value=now+.5):
            require(not state.ready(), 'a500ms-old result remained ready')
        with patch.object(storage.time, 'monotonic', return_value=now-.001):
            require(not state.ready(), 'future probe timestamp became fresh')
        store.publish(ConfigSnapshot.parse(protocol, document(2)))
        require(not state.ready(), 'an old-version probe satisfied a newer configuration')
        state._dependency_version, state._dependency_checked_at = 2, time.monotonic()
        require(state.ready(), 'fresh current-version state was rejected')
        state._dependency = False
        require(not state.ready(), 'failed probe was hidden by a recent timestamp')
        state._dependency = True
        store.publish(ConfigSnapshot.parse(protocol, document(3, desiredReady=False)))
        state._dependency_version = 3
        require(not state.ready(), 'operator not-ready was ignored')
        store.publish(ConfigSnapshot.parse(protocol, document(4)))
        state._dependency_version = 4
        state.draining = True
        require(not state.ready(), 'draining storage became ready')
        return dict(name='storage_ready_predicate_version_freshness_boundaries', passed=True,
            max_age_ms=500, actual_pg_evidence='StorageRpcAcceptance readiness isolation case')

'''
s=s.replace(marker,addition+'    for test in (explicit_empty_config, cancelled_stop, readiness_freshness):',1);p.write_text(s)
p=Path('tests/runtime/ConfigDiscoveryIntegrationTest.py');s=p.read_text(); marker='    def direct_find(self,node):'; assert marker in s
helper='''    def direct_ready(self, node):
        async def check():
            from shared.runtime.rpc import Client
            client = Client(self.protocol, '127.0.0.1', node.port,
                service_token=self.storage_token, caller_service='auth', target_service='storage')
            reply = await client.call('health.ready', timeout=1, correlation_id='actual-pg-readiness')
            require(reply == b'' and client.inflight == 0, 'Storage readiness retained RPC work')
        return asyncio.run(check())

''';s=s.replace(marker,helper+marker,1)
old="""                require(node.health('/health/alive')[0] == 200,'PG outage killed Storage liveness')"""; new=old+'''
                from shared.runtime.rpc import RpcError, UNAVAILABLE
                try:
                    self.direct_ready(node)
                except RpcError as error:
                    require(error.status == UNAVAILABLE, 'PG-down RPC readiness used another classification')
                else:
                    raise AssertionError('cached RPC readiness hid the actual PG outage')'''; assert old in s;s=s.replace(old,new,1)
old="""            self.until(lambda node=node:node.health('/health/ready')[0] == 200,node.name+' PG recovery',8)"""; assert old in s;s=s.replace(old,old+'\n            self.direct_ready(node)',1);p.write_text(s)
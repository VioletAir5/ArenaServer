from pathlib import Path
p=Path('.cache/day34-authority/apply_busy_probe_config_test.py');p.write_text(r'''from pathlib import Path
p=Path('tests/shared/runtime/ConfigTest.py');s=p.read_text();marker='    for test in (explicit_empty_config, cancelled_stop, readiness_freshness):';assert marker in s
addition='''+"'''"+'''    async def busy_probe_preserves_timestamp():
        from shared.runtime.config import ConfigSnapshot, ConfigStore
        from shared.runtime.protocol import Protocol
        from shared.runtime.rpc import RpcError, OVERLOADED
        class BusyWorker:
            calls = 0
            async def run(self, operation, context):
                context.check()
                self.calls += 1
                raise RpcError(OVERLOADED)
        worker = BusyWorker()
        protocol = Protocol(args.descriptor)
        state = storage._RuntimeState(SimpleNamespace(worker=worker),
            ConfigStore(ConfigSnapshot.parse(protocol, document())), 'node-a')
        state._dependency, state._dependency_version = True, 1
        checked = time.monotonic()-.1
        state._dependency_checked_at = checked
        task = asyncio.create_task(state._probe())
        try:
            await until(lambda:worker.calls == 1)
            require(state._probe_error == str(OVERLOADED), 'probe admission classification was lost')
            require(state._dependency and state.ready(), 'admission-only failure replaced the prior observation')
            require(state._dependency_checked_at == checked, 'overload renewed the readiness timestamp')
        finally:
            state.draining = True
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return dict(name='storage_probe_admission_unit_keeps_existing_timestamp', passed=True,
            actual_pg_evidence='StorageRpcAcceptance busy-probe SQL lock regression')

'''+"'''"+'''
s=s.replace(marker,addition+'    for test in (explicit_empty_config, cancelled_stop, readiness_freshness, busy_probe_preserves_timestamp):',1);p.write_text(s)
'''); print(str(p))
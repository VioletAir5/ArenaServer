from pathlib import Path
import hashlib
import shutil
root=Path('/home/wzt/ArenaServer')
current=(root/'services/storage/server.py').read_text()
old=current.replace('deduplicated=0,last_error_category=None,last_error_sqlstate=None)','deduplicated=0)')
old=old.replace('''                except Exception as error:
                    with self._lock:
                        self._counts["errors"] += 1
                        self._counts["last_error_category"] = (
                            error.category if isinstance(error,StorageError) else "internal")
                        self._counts["last_error_sqlstate"] = (
                            error.sqlstate if isinstance(error,StorageError) else None)''','''                except Exception:
                    with self._lock:
                        self._counts["errors"] += 1''')
old=old.replace('''            # Shield alone lets caller cancellation escape before the worker
            # joins. Keep joining through repeated cancellation so the enclosing
            # service cannot abandon SQL ownership or close its pool too early.
            pending = asyncio.wrap_future(self._future)
            while not pending.done():
                try:
                    await asyncio.shield(pending)
                except asyncio.CancelledError:
                    continue
            pending.result()''','''            # Cancelling this waiter never abandons a SQL-using worker and then
            # closes its pool. The caller must finish close before pool.close.
            await asyncio.shield(asyncio.wrap_future(self._future))''')
assert hashlib.sha256(old.encode()).hexdigest()=='00f7da9c25ebf219371abd83b2b1cfa97bfddd85bd85b20894f6afa5330c9df2'
snapshot=root/'.cache/day31-pump-old-source'
for relative in ['services/storage','shared/runtime']:
    shutil.copytree(root/relative,snapshot/relative,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
(snapshot/'services/storage/server.py').write_text(old)
print('Recovered exact old server 00f7 into isolated source snapshot')
p=root/'tests/storage/StorageRpcTest.py'
s=p.read_text()
s=s.replace('''            first,last = await service.worker.run(lambda work:work.ids.reserve(1),''','''            service.start()
            # This publisher claims the oldest eligible event. Drain fixture
            # backlog before creating the one identity whose shutdown we test.
            await self.wait_for(lambda:self.query("SELECT count(*) FROM arena.outbox "
                "WHERE state='pending'")[0][0]==0,"local publisher did not drain fixture backlog")
            first,last = await service.worker.run(lambda work:work.ids.reserve(1),''')
old='''            response = await service._save(self.message("SaveResultRequest",match=self.result(first)),
                Context(72,"pump-close-save",time.monotonic()+2,""))
            event = response.settlement.event_id
'''
assert old in s
s=s.replace(old,'')
s=s.replace('''            trigger_installed = True
            service.start()
            await self.wait_for''','''            trigger_installed = True
            response = await service._save(self.message("SaveResultRequest",match=self.result(first)),
                Context(72,"pump-close-save",time.monotonic()+2,""))
            event = response.settlement.event_id
            await self.wait_for''')
s=s.replace('''        cancelled_close = await self.pump_close_cancellation()
        return dict(default_off_preserved=True, pending_drained=pending,
            cancelled_close=cancelled_close,''','''        return dict(default_off_preserved=True, pending_drained=pending,''')
s=s.replace('''("opt_in_runtime_outbox_drain_dedup_and_inflight_shutdown", self.runtime_outbox)):''','''("opt_in_runtime_outbox_drain_dedup_and_inflight_shutdown", self.runtime_outbox),
            ("cancelled_publisher_close_joins_actual_sql_and_pool", self.pump_close_cancellation)):''')
p.write_text(s)
p=root/'.cache/day31-pump-cancel-repro.py'
s=p.read_text()
s=s.replace("sys.path.insert(0,str(root/'tests/storage'));sys.path.insert(0,str(root))", "sys.path.insert(0,str(root/'tests/storage'));sys.path.insert(0,str(root))\nif '--old-source' in sys.argv: sys.path.insert(0,str(root/'.cache/day31-pump-old-source'))")
s=s.replace("source_sha256=hashlib.sha256((root/'services/storage/server.py').read_bytes()).hexdigest()", "source_sha256=hashlib.sha256(Path(__import__('services.storage.server',fromlist=['StorageService']).__file__).read_bytes()).hexdigest()")
s=s.replace("('day31-pump-cancel-close-green.json' if report['passed'] else 'day31-pump-cancel-close-red.json')", "('day31-pump-cancel-close-old-source-red.json' if '--old-source' in sys.argv else 'day31-pump-cancel-close-green.json' if report['passed'] else 'day31-pump-cancel-close-fixed-red.json')")
p.write_text(s)
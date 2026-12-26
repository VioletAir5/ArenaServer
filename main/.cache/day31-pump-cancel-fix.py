from pathlib import Path
root=Path('/home/wzt/ArenaServer')
p=root/'services/storage/server.py'
s=p.read_text()
s=s.replace('''            deduplicated=0)''','''            deduplicated=0,last_error_category=None,last_error_sqlstate=None)''')
s=s.replace('''                except Exception:
                    with self._lock:
                        self._counts["errors"] += 1''','''                except Exception as error:
                    with self._lock:
                        self._counts["errors"] += 1
                        self._counts["last_error_category"] = (
                            error.category if isinstance(error,StorageError) else "internal")
                        self._counts["last_error_sqlstate"] = (
                            error.sqlstate if isinstance(error,StorageError) else None)''')
old='''            # Cancelling this waiter never abandons a SQL-using worker and then
            # closes its pool. The caller must finish close before pool.close.
            await asyncio.shield(asyncio.wrap_future(self._future))'''
new='''            # Shield alone lets caller cancellation escape before the worker
            # joins. Keep joining through repeated cancellation so the enclosing
            # service cannot abandon SQL ownership or close its pool too early.
            pending = asyncio.wrap_future(self._future)
            while not pending.done():
                try:
                    await asyncio.shield(pending)
                except asyncio.CancelledError:
                    continue
            pending.result()'''
assert old in s
s=s.replace(old,new)
p.write_text(s)
p=root/'.cache/day31-outbox-clock-repro.py'
s=p.read_text()
s=s.replace("self.base['LD_PRELOAD']=str(root/'.cache/day31-pg-clock-step.so')", "self.base['LD_PRELOAD']=os.environ['LD_PRELOAD']+':'+str(root/'.cache/day31-pg-clock-step.so')")
s=s.replace("day31-outbox-clock-repro.json", "day31-outbox-clock-green.json")
(root/'.cache/day31-outbox-clock-green.py').write_text(s)
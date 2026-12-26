from pathlib import Path
root=Path('/home/wzt/ArenaServer')
p=root/'services/storage/server.py'
s=p.read_text()
s=s.replace('''        self._projections = set()
        self.projection_rejected''','''        self._projections = set()
        self._close_task = None
        self.projection_rejected''')
old='''    async def close(self):
        await self.worker.close()
        if self.publisher is not None:
            await self.publisher.close()
        if self._projections:
            await asyncio.gather(*tuple(self._projections), return_exceptions=True)
        if self.redis is not None:
            await self.redis.close()
        self.database.close()
'''
new='''    async def close(self):
        # One owner-loop task owns the whole dependency shutdown. Shielding
        # only the publisher would still let cancellation abandon a later
        # projection/Redis await before pool closure.
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        while not self._close_task.done():
            try:
                await asyncio.shield(self._close_task)
            except asyncio.CancelledError:
                continue
        self._close_task.result()

    async def _close(self):
        await self.worker.close()
        try:
            if self.publisher is not None:
                await self.publisher.close()
            if self._projections:
                await asyncio.gather(*tuple(self._projections), return_exceptions=True)
            if self.redis is not None:
                await self.redis.close()
        finally:
            # Pool maintenance may be connecting; keep the owner loop pumping
            # while its finite worker shutdown joins those operations.
            await asyncio.to_thread(self.database.close)
'''
assert old in s
s=s.replace(old,new)
# A standalone publisher close joins its executor even if its worker itself
# has raised; callers still receive the failure after ownership is retired.
old='''        if self._future is not None:
            # Shield alone lets caller cancellation escape before the worker
            # joins. Keep joining through repeated cancellation so the enclosing
            # service cannot abandon SQL ownership or close its pool too early.
            pending = asyncio.wrap_future(self._future)
            while not pending.done():
                try:
                    await asyncio.shield(pending)
                except asyncio.CancelledError:
                    continue
            pending.result()
        if self._executor is not None:
            self._executor.shutdown(wait=True)
        with self._lock:
            self._counts["closed"] = True
'''
new='''        try:
            if self._future is not None:
                # Shield alone lets caller cancellation escape before the worker
                # joins. Keep joining through repeated cancellation so the enclosing
                # service cannot abandon SQL ownership or close its pool too early.
                pending = asyncio.wrap_future(self._future)
                while not pending.done():
                    try:
                        await asyncio.shield(pending)
                    except asyncio.CancelledError:
                        continue
                pending.result()
        finally:
            if self._executor is not None:
                self._executor.shutdown(wait=True)
            with self._lock:
                self._counts["closed"] = True
'''
assert old in s
s=s.replace(old,new)
p.write_text(s)
p=root/'tests/storage/StorageRpcTest.py'
s=p.read_text().replace('    async def pump_close_cancellation(self):','    async def pump_close_cancellation(self, *, service_close=True):')
s=s.replace('''            closing = asyncio.create_task(service.close())''','''            closing = asyncio.create_task(service.close() if service_close else service.publisher.close())''')
s=s.replace('''            require(service.publisher.stats["closed"] and not service.publisher.stats["active"]
                    and database.stats["closed"] and database.stats["checked_out"]==0,
                    "cancelled publisher close leaked its worker or pool")''','''            require(service.publisher.stats["closed"] and not service.publisher.stats["active"]
                    and database.stats["checked_out"]==0,
                    "cancelled publisher close leaked its actual SQL worker or loan")
            require(database.stats["closed"] == service_close,
                    "publisher and service pool ownership boundaries were confused")''')
s=s.replace('''            return dict(actual_inflight_sql=True,close_cancel_requests=2,published=True,
                worker_joined=True,pool_closed=True,checked_out=database.stats["checked_out"])''','''            await service.close()
            return dict(actual_inflight_sql=True,close_cancel_requests=2,published=True,
                scope="service" if service_close else "standalone_publisher",
                worker_joined=True,pool_closed=database.stats["closed"],checked_out=database.stats["checked_out"])''')
anchor='    async def runtime_outbox(self):'
s=s.replace(anchor,'''    async def cancelled_close_lifetimes(self):
        return dict(service=await self.pump_close_cancellation(),
                    publisher=await self.pump_close_cancellation(service_close=False))

'''+anchor)
s=s.replace('("cancelled_publisher_close_joins_actual_sql_and_pool", self.pump_close_cancellation)', '("cancelled_publisher_close_joins_actual_sql_and_pool", self.cancelled_close_lifetimes)')
p.write_text(s)
p=root/'.cache/day31-pump-cancel-repro.py'
s=p.read_text().replace('asyncio.run(test.pump_close_cancellation())',"asyncio.run(test.pump_close_cancellation(service_close='--standalone-pump' not in sys.argv))")
s=s.replace("'day31-pump-cancel-close-old-source-red.json' if '--old-source' in sys.argv", "('day31-pump-cancel-close-old-standalone-red.json' if '--standalone-pump' in sys.argv else 'day31-pump-cancel-close-old-source-red.json') if '--old-source' in sys.argv")
p.write_text(s)
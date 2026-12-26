from pathlib import Path
root=Path('/home/wzt/ArenaServer')
p=root/'tests/storage/PgFaultProxy.py'
s=p.read_text().replace('        self.cancel_connections = 0','        self.cancel_connections = 0\n        self.active_cancels = 0')
s=s.replace('        blocked = False\n        pumps = []','        blocked = False\n        is_cancel = False\n        pumps = []')
s=s.replace('                self.cancel_connections += 1','                is_cancel = True\n                self.active_cancels += 1\n                self.cancel_connections += 1')
s=s.replace('            self.tasks.discard(task)','            if is_cancel:\n                self.active_cancels -= 1\n            self.tasks.discard(task)')
s=s.replace('        if self.tasks or self.writers:', '        if self.tasks or self.writers or self.active_cancels:')
p.write_text(s)
p=root/'tests/storage/DeadlineCancellationTest.py'
s=p.read_text()
s=s.replace('        excess = max(0, time.monotonic()-context.deadline)\n        require(excess <= .02,', '        excess = time.monotonic()-context.deadline\n        require(abs(excess) <= .02,')
s=s.replace('            if cancel:\n                require(proxy.cancel_connections == 1,', '            await self.until(lambda: proxy.active_cancels == 0,\n                \'independent cancellation socket/task retained\', max(.0001, origin+.1-time.monotonic()))\n            remote_elapsed = None\n            if cancel:\n                require(proxy.cancel_connections == 1,')
s=s.replace("                    'reachable PostgreSQL query did not stop', .1)", "                    'reachable PostgreSQL query did not stop', max(.0001, origin+.1-time.monotonic()))\n                remote_elapsed = (time.monotonic()-origin)*1000")
s=s.replace('                remote_100ms_cancellation_claimed=False if cancel else True)', '                independent_cancel_resources_remaining=proxy.active_cancels,\n                reachable_backend_stopped_ms=remote_elapsed,\n                remote_100ms_cancellation_claimed=not cancel and not health)')
s=s.replace("            require(time.monotonic()-started <= .1, 'reachable backend cancellation exceeded100ms')", "            backend_elapsed = time.monotonic()-started\n            require(backend_elapsed <= .1, 'reachable backend cancellation exceeded100ms')")
s=s.replace('reachable_backend_cancelled_within_ms=(time.monotonic()-started)*1000,', 'reachable_backend_cancelled_within_ms=backend_elapsed*1000,')
s=s.replace("            held.cancel()\n            await asyncio.gather(held, return_exceptions=True)\n            await self.quiet(worker, database, time.monotonic())", "            held_cancelled = time.monotonic()\n            held.cancel()\n            await asyncio.gather(held, return_exceptions=True)\n            await self.quiet(worker, database, held_cancelled)")
s=s.replace('    async def run(self):\n        actions = [', '''    def socket_fds(self):
        result = 0
        for descriptor in Path('/proc/self/fd').iterdir():
            try:
                result += os.readlink(descriptor).startswith('socket:[')
            except FileNotFoundError:
                pass
        return result

    async def run(self):
        socket_baseline = self.socket_fds()
        self.report['socket_fd_baseline'] = socket_baseline
        actions = [''')
s=s.replace("            self.report['cases'].append(dict(name=name, passed=True,", "            await self.until(lambda: self.socket_fds() <= socket_baseline,\n                'closed pools/proxies leaked a physical socket descriptor', 1)\n            self.report['cases'].append(dict(name=name, passed=True, socket_fds_after=self.socket_fds(),")
s=s.replace("            final_checked_out=sum(p.stats['checked_out'] for p in self.pools))", "            final_checked_out=sum(p.stats['checked_out'] for p in self.pools),\n            socket_fds_after=self.socket_fds(),\n            note='100ms bound measures request workers/loans/retired waiters/cancel copies; pool refill is separately owned infrastructure, joined at shutdown.')")
p.write_text(s)
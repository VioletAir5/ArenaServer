from pathlib import Path
root=Path('/home/wzt/ArenaServer')
p=root/'tests/storage/PgFaultProxy.py'
s=p.read_text().replace('            self.writers.add(backend)\n            backend.write(first)', '            self.writers.add(backend)\n            if self.closing:\n                return\n            backend.write(first)')
s=s.replace('        for task in tuple(self.tasks):\n            task.cancel()\n        await asyncio.gather(*tuple(self.tasks), return_exceptions=True)', '        # Socket closure wakes readers without a second cancellation tearing\n        # through a handler which is already running its finally cleanup.\n        await asyncio.wait_for(asyncio.gather(*tuple(self.tasks), return_exceptions=True), 1)')
p.write_text(s)
p=root/'tests/storage/DeadlineCancellationTest.py'
s=p.read_text().replace("                self.report['failure_tcp_sockets'] = Path('/proc/self/net/tcp').read_text()\n                self.report['failure_unix_sockets'] = Path('/proc/self/net/unix').read_text()", "                inodes = {value.partition('[')[2].rstrip(']') for value in self.report['failure_socket_fds'].values()}\n                self.report['failure_own_socket_rows'] = [line for name in ('tcp', 'unix') for line in Path('/proc/self/net/'+name).read_text().splitlines() if any(inode in line.split() for inode in inodes)]")
p.write_text(s)
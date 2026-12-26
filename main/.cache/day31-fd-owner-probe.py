from pathlib import Path
p=Path('/home/wzt/ArenaServer/tests/storage/DeadlineCancellationTest.py')
s=p.read_text().replace('import os\n','import os\nimport socket\n')
anchor="                self.report['failure_tasks'] = [dict(name=t.get_name(), stack=[f.f_code.co_name for f in t.get_stack()]) for t in asyncio.all_tasks()]"
extra=anchor+'''
                self.report['failure_socket_owners'] = []
                for item in gc.get_objects():
                    if isinstance(item, socket.socket) and item.fileno() >= 0:
                        self.report['failure_socket_owners'].append(dict(fd=item.fileno(), local=item.getsockname(), peer=item.getpeername(), referrers=[type(ref).__name__ for ref in gc.get_referrers(item) if not isinstance(ref, list)]))
                self.report['failure_transports'] = []
                for item in gc.get_objects():
                    if isinstance(item, asyncio.BaseTransport):
                        try:
                            sock = item.get_extra_info('socket')
                            if sock is not None and sock.fileno() >= 0:
                                self.report['failure_transports'].append(dict(type=type(item).__name__, fd=sock.fileno(), closing=item.is_closing(), state=sorted(vars(item))))
                        except Exception:
                            pass'''
assert anchor in s
s=s.replace(anchor,extra)
p.write_text(s)
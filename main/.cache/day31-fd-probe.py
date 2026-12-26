from pathlib import Path
p=Path('/home/wzt/ArenaServer/tests/storage/DeadlineCancellationTest.py')
s=p.read_text().replace('import hashlib\n','import hashlib\nimport gc\n')
s=s.replace("        self.pools, self.report = [], dict", "        self.proxies = []\n        self.pools, self.report = [], dict")
s=s.replace("        proxy = await PgFaultProxy(self.cluster.socket/'.s.PGSQL.5432').start()", "        proxy = await PgFaultProxy(self.cluster.socket/'.s.PGSQL.5432').start()\n        self.proxies.append(proxy)")
anchor="                require(False, message)"
extra='''                self.report['failure_proxies'] = [dict(port=p.port, tasks=len(p.tasks), writers=len(p.writers), closing=p.closing) for p in self.proxies]
                self.report['failure_stream_writers'] = []
                for item in gc.get_objects():
                    if isinstance(item, asyncio.StreamWriter):
                        try:
                            sock = item.get_extra_info('socket')
                            self.report['failure_stream_writers'].append(dict(fd=sock.fileno(), sockname=item.get_extra_info('sockname'), peername=item.get_extra_info('peername'), closing=item.is_closing()))
                        except Exception:
                            pass
                self.report['failure_tasks'] = [dict(name=t.get_name(), stack=[f.f_code.co_name for f in t.get_stack()]) for t in asyncio.all_tasks()]
                require(False, message)'''
assert anchor in s
s=s.replace(anchor,extra)
p.write_text(s)
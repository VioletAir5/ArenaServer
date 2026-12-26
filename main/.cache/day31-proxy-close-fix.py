from pathlib import Path
p=Path('/home/wzt/ArenaServer/tests/storage/PgFaultProxy.py')
s=p.read_text().replace('        self.peak = 0', '        self.peak = 0\n        self.closing = False')
old='''    async def _accept(self, reader, writer):
        task = asyncio.current_task()
        if len(self.tasks) >= 16:
            writer.close()
            return
        self.tasks.add(task)
        self.writers.add(writer)
        self.peak = max(self.peak, len(self.tasks))
'''
new='''    def _accept(self, reader, writer):
        # Register ownership in the synchronous accept callback. An async
        # callback could start after close() took its task/writer snapshot.
        if self.closing or len(self.tasks) >= 16:
            writer.close()
            return
        self.writers.add(writer)
        task = asyncio.create_task(self._serve(reader, writer))
        self.tasks.add(task)
        self.peak = max(self.peak, len(self.tasks))

    async def _serve(self, reader, writer):
        task = asyncio.current_task()
'''
assert old in s
s=s.replace(old,new)
s=s.replace('    async def close(self):\n        if self.server', '    async def close(self):\n        self.closing = True\n        if self.server')
p.write_text(s)
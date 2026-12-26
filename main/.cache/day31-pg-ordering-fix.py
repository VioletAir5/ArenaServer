from pathlib import Path
root=Path('/home/wzt/ArenaServer')
p=root/'tests/storage/PgFaultProxy.py'
s=p.read_text().replace('    async def close(self):\n', '''    async def disconnect(self):
        """Release a failed test's blocked peers without closing its listener."""
        for writer in tuple(self.writers):
            writer.close()
        await asyncio.sleep(0)

    async def close(self):
''')
p.write_text(s)
p=root/'tests/storage/DeadlineCancellationTest.py'
s=p.read_text()
old='''        # Closing the test proxy first also releases old/broken implementations
        # after a red assertion, rather than abandoning a non-daemon SQL thread.
        await proxy.close()
        await asyncio.wait_for(worker.close(), 3)
        database.close()
'''
new='''        # Stop the connection producer before its proxy dependency. Leaving
        # refill connects alive while closing a Python 3.10 asyncio listener can
        # race raw accept/transport construction and leak a test-owned socket.
        # A red assertion may first need to release blocked peers, but keeps the
        # listener available until the actual worker/pool have joined.
        if worker.stats['active']:
            await proxy.disconnect()
        await asyncio.wait_for(worker.close(), 3)
        await asyncio.to_thread(database.close)
        await proxy.close()
'''
assert old in s
s=s.replace(old,new)
# Keep targeted own-FD diagnostics, without a broad GC object/stack dump in the
# permanent test; the deterministic stdlib repro retains the ownership proof.
s=s.replace('import gc\n','').replace('import socket\n','')
a=s.index("                self.report['failure_stream_writers'] = []")
b=s.index('                require(False, message)',a)
s=s[:a]+s[b:]
s=s.replace("        selected = args.source_root or args.repository_root", "        self.report['test_source_hashes'] = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (Path(__file__), Path(__file__).with_name('PgFaultProxy.py'))}\n        selected = args.source_root or args.repository_root")
p.write_text(s)
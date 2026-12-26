import asyncio
import gc
import json
import os
from pathlib import Path

async def reproduce():
    loop=asyncio.get_running_loop()
    original=loop._accept_connection2
    entered, release=asyncio.Event(), asyncio.Event()
    accepted=[]
    async def paused(*args, **kwargs):
        accepted.append(args[1].fileno())
        entered.set()
        await release.wait()
        await original(*args, **kwargs)
    loop._accept_connection2=paused
    def receive(reader,writer):
        writer.close()
    baseline={p.name:os.readlink(p) for p in Path('/proc/self/fd').iterdir() if p.exists() and os.readlink(p).startswith('socket:[')}
    server=await asyncio.start_server(receive,'127.0.0.1',0)
    reader,writer=await asyncio.open_connection('127.0.0.1',server.sockets[0].getsockname()[1])
    await entered.wait()
    server.close()
    await server.wait_closed()
    release.set()
    await asyncio.sleep(.01)
    writer.close()
    await writer.wait_closed()
    await asyncio.sleep(.01)
    after={p.name:os.readlink(p) for p in Path('/proc/self/fd').iterdir() if p.exists() and os.readlink(p).startswith('socket:[')}
    transports=[]
    for item in gc.get_objects():
        if isinstance(item,asyncio.BaseTransport):
            try:
                sock=item.get_extra_info('socket')
                if sock is not None and sock.fileno() in accepted:
                    transports.append(dict(type=type(item).__name__,fd=sock.fileno(),attributes=sorted(vars(item))))
            except Exception:
                pass
    report=dict(python_version=__import__('sys').version,baseline=baseline,after=after,accepted_fd=accepted,partial_transports=transports,
                mechanism='listener closed after raw accept, before _accept_connection2 creates transport; Server._attach assertion swallowed with raw socket retained')
    Path('build/tests/storage/day31-python310-accept-close-red.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
    assert len(after)>len(baseline),'expected old asyncio raw accept socket leak'
    loop._accept_connection2=original

asyncio.run(reproduce())
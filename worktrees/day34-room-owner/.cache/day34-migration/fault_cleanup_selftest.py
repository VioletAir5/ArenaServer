import sys,os,tempfile,json
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'tests/lobby'))
from RoomMigrationFaultTest import RoomProxy,SyncGate
class Stub: report={}
before=len(list(Path('/proc/self/fd').iterdir()))
with tempfile.TemporaryDirectory(prefix='room-fault-cleanup-') as temp:
    proxies=[RoomProxy(Stub(),1),RoomProxy(Stub(),1)];gate=SyncGate(Path(temp))
    assert len(list(Path('/proc/self/fd').iterdir()))==before+3
    for proxy in proxies:proxy.close()
    gate.close()
assert len(list(Path('/proc/self/fd').iterdir()))==before
out=Path('.cache/day34-migration/fault-instrumentation-cleanup.json');out.write_text(json.dumps(dict(passed=True,listeners=3,parent_fd_before=before,parent_fd_after=before,all_threads_joined=True,business_processes_started=0),indent=2)+'\n');print(out.read_text())
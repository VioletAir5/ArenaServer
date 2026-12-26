from pathlib import Path
from types import SimpleNamespace
import inspect
import json
import subprocess
import sys
import time
import types
root=Path('/home/wzt/ArenaServer')
sys.path.insert(0,str(root/'tests/storage'))
sys.path.insert(0,str(root))
source=(root/'tests/storage/RepositoryBoundaryTest.py').read_text()
source=source.replace('''                    if first:
                        winner_ack.set()''','''                    DEBUG_EVENTS.append(dict(at=time.monotonic(), phase='commit_ack', thread=identity, first=first))
                    if first:
                        winner_ack.set()''')
source=source.replace('MAX_ID = (1 << 64) - 1', 'DEBUG_EVENTS = []\nMAX_ID = (1 << 64) - 1')
source=source.replace('''                try:
                    return super().commit()
                except parent.pg.Error as error:
                    with lock:
                        failures.append(error.sqlstate)
                    raise
        database = self.pool(max_size=2''','''                DEBUG_EVENTS.append(dict(at=time.monotonic(), phase='commit_enter', thread=identity, first=first))
                try:
                    result = super().commit()
                    DEBUG_EVENTS.append(dict(at=time.monotonic(), phase='commit_ack', thread=identity, first=first))
                    return result
                except parent.pg.Error as error:
                    DEBUG_EVENTS.append(dict(at=time.monotonic(), phase='commit_error', thread=identity, first=first, sqlstate=error.sqlstate))
                    with lock:
                        failures.append(error.sqlstate)
                    raise
        database = self.pool(max_size=2''')
source=source.replace('''                values = (uow.accounts.get(left),uow.accounts.get(right))''','''                DEBUG_EVENTS.append(dict(at=time.monotonic(), phase='callback_enter', thread=threading.get_ident(), target=target, attempt=calls[target]))
                values = (uow.accounts.get(left),uow.accounts.get(right))
                DEBUG_EVENTS.append(dict(at=time.monotonic(), phase='snapshot_read', thread=threading.get_ident(), target=target, attempt=calls[target], states=[v.state for v in values]))''')
module=types.ModuleType('day31_commit_repro')
module.__file__=str(root/'tests/storage/RepositoryBoundaryTest.py')
exec(compile(source,module.__file__,'exec'),module.__dict__)
import psycopg
from services.storage import application,database,repositories,transactions
args=SimpleNamespace(repository_root=root,pg_bin=root/'.cache/postgresql14/root/usr/lib/postgresql/14/bin',pg_share=root/'.cache/postgresql14/root/usr/share/postgresql/14',pg_lib=None)
cluster=module.RepositoryCluster(args)
test=module.Acceptance(args,cluster,psycopg,database,transactions,repositories,application)
report=dict(passed=False,mode='fixed fixture with post-release retry fence under controlled COMMIT flush overlap' if 'retry_after_winner_ack' in source else 'old fixture controlled COMMIT flush overlap',events=module.DEBUG_EVENTS)
original=module.require
def require(value,message):
    if not value and message=='COMMIT serialization did not retry exactly the whole transaction':
        frame=inspect.currentframe().f_back
        report['observed_attempts']=[r.attempts for r in frame.f_locals['results']]
        report['observed_failures']=[r.failures for r in frame.f_locals['results']]
        report['callback_calls']=frame.f_locals['calls']
    original(value,message)
module.require=require
try:
    cluster.start()
    test.setup()
    test.query('ALTER DATABASE arena_repository_boundary SET commit_delay=100000')
    test.query('ALTER DATABASE arena_repository_boundary SET commit_siblings=0')
    details=test.serialization_commit_retry()
    report.update(passed=True,result=details)
except Exception as error:
    report['error']=str(error)
finally:
    for pool in test.pools:
        pool.close()
    report['pg_log']=cluster.log.read_text()[-6000:] if cluster.log.exists() else ''
    cluster.close()
    report['cluster_cleaned']=not cluster.root.exists()
path=root/'build/tests/storage/day31-commit-overlap-repro.json'
path.write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({k:v for k,v in report.items() if k!='pg_log'},indent=2))
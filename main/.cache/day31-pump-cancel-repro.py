from pathlib import Path
from types import SimpleNamespace
import asyncio
import hashlib
import inspect
import json
import sys
root=Path('/home/wzt/ArenaServer')
sys.path.insert(0,str(root/'tests/storage'));sys.path.insert(0,str(root))
if '--old-source' in sys.argv: sys.path.insert(0,str(root/'.cache/day31-pump-old-source'))
import StorageRpcTest as test_module
args=SimpleNamespace(repository_root=root,descriptor=root/'build/shared/generated/rpc.desc',pg_bin=root/'.cache/postgresql14/root/usr/lib/postgresql/14/bin',pg_share=root/'.cache/postgresql14/root/usr/share/postgresql/14',pg_lib=None,native_probe=None)
cluster=test_module.Cluster(args);test=test_module.Acceptance(args,cluster)
report=dict(passed=False,source_sha256=hashlib.sha256(Path(__import__('services.storage.server',fromlist=['StorageService']).__file__).read_bytes()).hexdigest())
original=test_module.require
def observed(value,message):
    if not value:
        frame=inspect.currentframe().f_back
        if frame.f_code.co_name=='pump_close_cancellation':
            service=frame.f_locals['service'];database=frame.f_locals['database']
            report['failure_state']=dict(publisher=service.publisher.stats,pool=database.stats,
                close_done=frame.f_locals['closing'].done(),close_cancelled=frame.f_locals['closing'].cancelled())
    original(value,message)
test_module.require=observed
try:
    cluster.start();test.setup();test.stop()
    report['result']=asyncio.run(test.pump_close_cancellation(service_close='--standalone-pump' not in sys.argv));report['passed']=True
except Exception as error:report['error']=str(error)
finally:
    test.stop();cluster.close();report['cluster_cleaned']=not cluster.root.exists()
path=root/'build/tests/storage'/(('day31-pump-cancel-close-old-standalone-red.json' if '--standalone-pump' in sys.argv else 'day31-pump-cancel-close-old-source-red.json') if '--old-source' in sys.argv else 'day31-pump-cancel-close-green.json' if report['passed'] else 'day31-pump-cancel-close-fixed-red.json')
path.write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
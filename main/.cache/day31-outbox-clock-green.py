from pathlib import Path
import inspect
import json
import os
import subprocess
import sys
import types
root=Path('/home/wzt/ArenaServer')
sys.path.insert(0,str(root/'tests/storage'))
sys.path.insert(0,str(root))
source=(root/'tests/storage/StorageRpcTest.py').read_text()
bootstrap="""import json,sys,time
import services.storage.server as service
original=service._PublisherTransactions.run
def traced(self, operation):
    before=time.monotonic()
    try:
        result=original(self,operation)
    except Exception as error:
        print(json.dumps(dict(publisher_error=getattr(error,'category',type(error).__name__),sqlstate=getattr(error,'sqlstate',None),attempts=getattr(error,'attempts',None),elapsed=time.monotonic()-before,operation_line=operation.__code__.co_firstlineno)),file=sys.stderr,flush=True)
        raise
    if time.monotonic()-before>.05:
        print(json.dumps(dict(publisher_slow=time.monotonic()-before,operation_line=operation.__code__.co_firstlineno)),file=sys.stderr,flush=True)
    return result
service._PublisherTransactions.run=traced
service.main()
"""
source=source.replace('[sys.executable, "-m", "services.storage.server",','[sys.executable, "-c", '+repr(bootstrap)+',')
source=source.replace('        self.log.append(stopped)','        stopped["diagnostic_child_stderr"] = error\n        self.log.append(stopped)')

anchor='''            self.stop()
        finally:
            self.query("DROP TRIGGER rpc_slow_consumer'''
assert anchor in source
source=source.replace(anchor,'''            (self.cluster.root/'clock-step').touch()
            self.stop()
        finally:
            self.query("DROP TRIGGER rpc_slow_consumer''')
module=types.ModuleType('outbox_clock_repro')
module.__file__=str(root/'tests/storage/StorageRpcTest.py')
exec(compile(source,module.__file__,'exec'),module.__dict__)
subprocess.run(['/usr/bin/gcc-15','-shared','-fPIC','-std=gnu11',str(root/'.cache/day31-pg-clock-step.c'),'-o',str(root/'.cache/day31-pg-clock-step.so')],check=True)
diagnostic={}
base=module.Cluster
class StepCluster(base):
    def __init__(self,args):
        super().__init__(args)
        self.base['LD_PRELOAD']=os.environ['LD_PRELOAD']+':'+str(root/'.cache/day31-pg-clock-step.so')
        self.base['ARENA_PRIVATE_CLOCK_STEP_FILE']=str(self.root/'clock-step')
    def close(self):
        if self.log.exists(): diagnostic['pg_log_tail']=self.log.read_text()[-12000:]
        super().close()
module.Cluster=StepCluster
original=module.require
def observed(value,message):
    if not value and message=='shutdown abandoned an in-flight acknowledgement':
        frame=inspect.currentframe().f_back
        test=frame.f_locals['self']
        diagnostic['shutdowns']=test.log
        diagnostic['event']=str(frame.f_locals['live_event'])
        diagnostic['event_time_facts']=test.query('SELECT state,created_at,updated_at,available_at,last_attempt_at,published_at,clock_timestamp() FROM arena.outbox WHERE event_id=%s',(frame.f_locals['live_event'],))
    original(value,message)
module.require=observed
path=root/'build/tests/storage/day31-outbox-clock-green.json'
sys.argv=['StorageRpcTest.py','--repository-root',str(root),'--pg-bin',str(root/'.cache/postgresql14/root/usr/lib/postgresql/14/bin'),'--pg-share',str(root/'.cache/postgresql14/root/usr/share/postgresql/14'),'--descriptor',str(root/'build/shared/generated/rpc.desc'),'--report',str(path),'--native-probe',str(root/'build/tests/shared/rpc/arena_storage_probe')]
try:
    module.main()
except Exception as error:
    diagnostic['exception']=str(error)
if path.exists():
    report=json.loads(path.read_text());report['controlled_clock_diagnostics']=diagnostic
else:report=dict(controlled_clock_diagnostics=diagnostic)
path.write_text(json.dumps(report,indent=2,default=str)+'\n')
print(json.dumps({k:v for k,v in diagnostic.items() if k!='pg_log_tail'},indent=2,default=str))
print('\n'.join(line for line in diagnostic.get('pg_log_tail','').splitlines() if 'ERROR:' in line or 'STATEMENT:' in line)[-4000:])
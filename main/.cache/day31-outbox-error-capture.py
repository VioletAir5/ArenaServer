from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/day31-outbox-clock-repro.py')
s=p.read_text()
anchor="source=(root/'tests/storage/StorageRpcTest.py').read_text()"
extra=anchor+'''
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
source=source.replace('        self.log.append(stopped)','        stopped["diagnostic_child_stderr"] = error\\n        self.log.append(stopped)')
'''
assert anchor in s
s=s.replace(anchor,extra)
p.write_text(s)
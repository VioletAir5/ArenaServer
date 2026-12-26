from pathlib import Path
from types import SimpleNamespace
import argparse,asyncio,hashlib,json,os,subprocess,sys,tempfile,time,types
from datetime import datetime
root=Path('/home/wzt/ArenaServer')
parser=argparse.ArgumentParser();parser.add_argument('--mode');args=parser.parse_args()
backward=root/'.cache/day31-clock-step-back-v2.so'
if args.mode is None:
    for green in (False,True):
        with tempfile.TemporaryDirectory(prefix='arena-outbox-clock-causal-') as tmp:
            env=dict(os.environ,LD_PRELOAD=str(backward),ARENA_PRIVATE_CLOCK_STEP_FILE=tmp+'/step')
            command=[str(root/'.cache/storage-venv/bin/python'),str(Path(__file__)),'--mode','green' if green else 'red']
            if green:command=[sys.executable,str(root/'tests/shared/clock/RunWithClock.py'),'--clock-shim',str(root/'build/tests/shared/clock/libarena_test_clock.so'),'--']+command
            subprocess.run(command,env=env,check=True,timeout=30)
            p=root/'build/tests/storage'/f'day31-outbox-clock-v2-{"green" if green else "red"}.json'
            r=json.loads(p.read_text());assert r['passed']==green,r
    for case in ('asset','settlement'):
        for mode in ('red','green'):
            p=root/'build/tests/storage'/f'day31-{case}-clock-{mode}.json';r=json.loads(p.read_text())
            dso=root/('.cache/day31-clock-step-forward-v2.so' if case=='asset' else '.cache/day31-clock-step-back-v2.so')
            r['injector_sha256']=hashlib.sha256(dso.read_bytes()).hexdigest()
            r['measured_step']=dict(monotonic_elapsed_ms=(r['after_step']['monotonic']-r['before_step']['monotonic'])*1000,database_civil_delta_ms=(datetime.fromisoformat(r['after_step']['database_civil'])-datetime.fromisoformat(r['before_step']['database_civil'])).total_seconds()*1000)
            p.write_text(json.dumps(r,indent=2)+'\n')
    print('Exact outbox consume/ack shutdown: corrected copied-path injection red -> common-origin green',flush=True)
    sys.exit(0)
sys.path[:0]=[str(root),str(root/'tests/storage')]
source=(root/'tests/storage/StorageRpcTest.py').read_text()
anchor='''            self.stop()
        finally:
            self.query("DROP TRIGGER rpc_slow_consumer'''
assert anchor in source
source=source.replace(anchor,'''            self.report["clock_before_step"] = dict(monotonic=time.monotonic(),database_civil=str(self.query("SELECT clock_timestamp()")[0][0]))
            Path(os.environ["ARENA_PRIVATE_CLOCK_STEP_FILE"]).touch()
            self.report["clock_after_step"] = dict(monotonic=time.monotonic(),database_civil=str(self.query("SELECT clock_timestamp()")[0][0]))
            self.stop()
        finally:
            self.query("DROP TRIGGER rpc_slow_consumer''')
module=types.ModuleType('outbox_clock_v2');module.__file__=str(root/'tests/storage/StorageRpcTest.py');exec(compile(source,module.__file__,'exec'),module.__dict__)
fixture=SimpleNamespace(repository_root=root,descriptor=root/'build/shared/generated/rpc.desc',pg_bin=root/'.cache/postgresql14/root/usr/lib/postgresql/14/bin',pg_share=root/'.cache/postgresql14/root/usr/share/postgresql/14',pg_lib=None,native_probe=None)
cluster=module.Cluster(fixture);test=module.Acceptance(fixture,cluster)
async def focused():
    await test.case('persist_restart_idempotent_result_with_redis_down',test.persist_restart_replay)
    await test.case('opt_in_runtime_outbox_drain_dedup_and_inflight_shutdown',test.runtime_outbox)
try:
    cluster.start();test.setup();asyncio.run(focused());test.report['passed']=True
except Exception as error:test.report.update(error=str(error),error_type=type(error).__name__)
finally:
    test.stop();test.report['service_shutdowns']=test.log
    if cluster.log.exists():test.report['server_log_tail']=cluster.log.read_text(errors='replace')[-8000:]
    cluster.close();test.report['cluster_cleaned']=not cluster.root.exists()
    test.report['injector_sha256']=hashlib.sha256(backward.read_bytes()).hexdigest()
    test.report['injector_path_storage']='copied 4096-byte static buffer, independent of PostgreSQL setproctitle environ relocation'
    test.report['source_sha256']={str(v):hashlib.sha256((root/v).read_bytes()).hexdigest() for v in map(Path,['services/storage/server.py','tests/storage/StorageRpcTest.py'])}
    before,after=test.report['clock_before_step'],test.report['clock_after_step']
    test.report['measured_step']=dict(monotonic_elapsed_ms=(after['monotonic']-before['monotonic'])*1000,database_civil_delta_ms=(datetime.fromisoformat(after['database_civil'])-datetime.fromisoformat(before['database_civil'])).total_seconds()*1000)
    p=root/'build/tests/storage'/f'day31-outbox-clock-v2-{args.mode}.json';p.write_text(json.dumps(test.report,indent=2)+'\n')
    print(json.dumps({k:v for k,v in test.report.items() if k in ('passed','error','clock_before_step','clock_after_step','measured_step','outbox_shutdown','cluster_cleaned')}),flush=True)
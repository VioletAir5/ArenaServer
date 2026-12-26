from pathlib import Path
import argparse,hashlib,json,os,subprocess,sys,tempfile,threading,time
from types import SimpleNamespace
root=Path('/home/wzt/ArenaServer')
sys.path[:0]=[str(root),str(root/'tests/storage')]
parser=argparse.ArgumentParser();parser.add_argument('--case',choices=['asset','settlement']);parser.add_argument('--output');args=parser.parse_args()
if not args.case:
    old=(root/'.cache/day31-pg-clock-step.c').read_text().replace('#include <stdlib.h>', '#include <stdlib.h>\n#include <string.h>').replace('static const char* step_file;', 'static char step_file[4096];').replace('step_file=getenv("ARENA_PRIVATE_CLOCK_STEP_FILE");', 'const char* path=getenv("ARENA_PRIVATE_CLOCK_STEP_FILE"); if(path)strncpy(step_file,path,sizeof(step_file)-1);').replace('return step_file &&', 'return step_file[0] &&')
    backward=root/'.cache/day31-clock-step-back-v2.c';backward.write_text(old)
    subprocess.run(['/usr/bin/gcc-15','-shared','-fPIC','-std=gnu11',str(backward),'-o',str(root/'.cache/day31-clock-step-back-v2.so')],check=True)
    forward=root/'.cache/day31-clock-step-forward-v2.c';forward.write_text(old.replace('tv_sec-=6','tv_sec+=6'))
    subprocess.run(['/usr/bin/gcc-15','-shared','-fPIC','-std=gnu11',str(forward),'-o',str(root/'.cache/day31-clock-step-forward-v2.so')],check=True)
    for case in ('asset','settlement'):
        for green in (False,True):
            with tempfile.TemporaryDirectory(prefix='arena-clock-causal-') as tmp:
                env=dict(os.environ,ARENA_PRIVATE_CLOCK_STEP_FILE=tmp+'/step')
                dso=root/('.cache/day31-clock-step-forward-v2.so' if case=='asset' else '.cache/day31-clock-step-back-v2.so')
                env['LD_PRELOAD']=str(dso)
                output=root/f'build/tests/storage/day31-{case}-clock-'+('green.json' if green else 'red.json') if False else root/'build/tests/storage'/f'day31-{case}-clock-{"green" if green else "red"}.json'
                command=[str(root/'.cache/storage-venv/bin/python'),str(Path(__file__)),'--case',case,'--output',str(output)]
                if green:command=[sys.executable,str(root/'tests/shared/clock/RunWithClock.py'),'--clock-shim',str(root/'build/tests/shared/clock/libarena_test_clock.so'),'--']+command
                subprocess.run(command,env=env,check=True,timeout=35)
                report=json.loads(output.read_text());assert report['passed']==green,report
    print('BOTH EXACT EXISTING CASES: controlled clock red -> common-origin green',flush=True)
    sys.exit(0)
import psycopg
from services.storage import application,database,repositories,transactions,assets
import AssetTransferTest as at
import SettlementOutboxTest as st
fixture=SimpleNamespace(repository_root=root,pg_bin=root/'.cache/postgresql14/root/usr/lib/postgresql/14/bin',pg_share=root/'.cache/postgresql14/root/usr/share/postgresql/14',pg_lib=None)
cluster=(at.AssetCluster if args.case=='asset' else st.RepositoryCluster)(fixture)
test=at.Acceptance(fixture,cluster,psycopg,assets) if args.case=='asset' else st.Acceptance(fixture,cluster,psycopg,database,transactions,repositories,application)
report=dict(case=args.case,passed=False,common_origin=bool(os.environ.get('ARENA_TEST_CLOCK_REALTIME_NS')),source_sha256=hashlib.sha256((root/('tests/storage/AssetTransferTest.py' if args.case=='asset' else 'tests/storage/SettlementOutboxTest.py')).read_bytes()).hexdigest())
started=time.monotonic();thread=None;thread_error=[]
def stamp():return dict(monotonic=time.monotonic(),python_civil=time.time(),database_civil=str(test.query('SELECT clock_timestamp()')[0][0]))
try:
    cluster.start();test.setup()
    if args.case=='asset':
        report['deadlock_timeout']=test.query('SHOW deadlock_timeout')[0][0]
        def step_when_waiting():
            try:
                limit=time.monotonic()+5
                while time.monotonic()<limit:
                    rows=test.query("SELECT pid,wait_event_type,query FROM pg_stat_activity WHERE datname=current_database() AND application_name='arena-assets' AND wait_event_type='Lock'")
                    if len(rows)==2:
                        report['actual_blocked_backends']=rows;report['before_step']=stamp();Path(os.environ['ARENA_PRIVATE_CLOCK_STEP_FILE']).touch();report['after_step']=stamp();return
                    time.sleep(.002)
                raise AssertionError('both actual lock waiters never appeared')
            except BaseException as error:thread_error.append(str(error))
        thread=threading.Thread(target=step_when_waiting);thread.start()
        report['result']=test.deadlock()
    else:
        test.atomic_credit_and_replay();test.rollback_all_writes();test.consumer_dedup_and_failure()
        report['before_step']=stamp();Path(os.environ['ARENA_PRIVATE_CLOCK_STEP_FILE']).touch();report['after_step']=stamp()
        report['result']=test.leases_and_retry_deadline()
    report['passed']=True
except Exception as error:
    report['error']=str(error);report['error_type']=type(error).__name__
    if isinstance(error,transactions.StorageError):report['storage_error']=dict(category=error.category,sqlstate=error.sqlstate,failures=error.failures,attempts=error.attempts,elapsed=error.elapsed)
finally:
    if thread:thread.join(timeout=1)
    report['thread_error']=thread_error
    if args.case=='settlement':
        report['pending_time_facts']=test.query("SELECT o.event_id,o.state,o.available_at,o.updated_at,d.leased_until,d.dead_at,clock_timestamp() FROM arena.outbox o LEFT JOIN arena.outbox_delivery d USING(event_id) WHERE o.state='pending'")
        for pool in test.pools:pool.close()
        report['pool_stats']=[p.stats for p in test.pools]
    if cluster.log.exists():report['server_log_tail']=cluster.log.read_text(errors='replace')[-7000:]
    cluster.close();report['cluster_cleaned']=not cluster.root.exists();report['elapsed']=time.monotonic()-started
    Path(args.output).write_text(json.dumps(report,indent=2,default=str)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k not in ('server_log_tail','pool_stats')},default=str),flush=True)
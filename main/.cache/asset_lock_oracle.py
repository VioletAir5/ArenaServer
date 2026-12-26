import argparse
import json
import os
from pathlib import Path
import sys
import time
root=Path.cwd()
sys.path[:0]=[str(root/'tests/storage'),str(root)]
for name in tuple(os.environ):
    if name.startswith('PG'):
        os.environ.pop(name)
import psycopg
from services.storage import assets
from AssetTransferTest import Acceptance, AssetCluster
args=argparse.Namespace(repository_root=root,
    pg_bin=root/'.cache/postgresql14/root/usr/lib/postgresql/14/bin',
    pg_share=root/'.cache/postgresql14/root/usr/share/postgresql/14',pg_lib=None)
cluster=AssetCluster(args)
test=Acceptance(args,cluster,psycopg,assets)
report=test.report
started=time.monotonic()
try:
    cluster.start()
    test.setup()
    test.case('existing_real_lock_timeout_shared_bulk_oracle',test.nonretry_and_timeouts)
    report['passed']=True
except Exception as error:
    report['passed']=False
    report['error']=f'{type(error).__name__}: {error}'
    if cluster.log.exists():
        report['server_log_tail']=cluster.log.read_text(errors='replace')[-6000:]
finally:
    try:
        report['lock_item_balances']=test.balances(240)
        report['lock_item_receipts']=test.query('SELECT count(*) FROM arena.asset_transfer WHERE item_id=240')[0][0]
    except Exception:
        pass
    cluster.close()
    report['cluster_cleaned']=not cluster.root.exists()
    report['elapsed']=time.monotonic()-started
    output=root/'build/tests/storage'/('asset-lock-timeout-oracle-'+sys.argv[1]+'.json')
    output.write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(dict(passed=report['passed'],error=report.get('error'),elapsed=report['elapsed'],report=str(output))))
raise SystemExit(0 if report['passed'] else 1)

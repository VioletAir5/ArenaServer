from argparse import Namespace
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
root = Path.cwd()
sys.path[:0] = [str(root), str(root/'tests/storage')]
import psycopg
from SettlementOutboxTest import Acceptance, RepositoryCluster
from services.storage import application, database, repositories, transactions
pg = Path('/home/wzt/ArenaServer/.cache/postgresql14/root/usr')
args = Namespace(repository_root=root, pg_bin=pg/'lib/postgresql/14/bin',
                 pg_share=pg/'share/postgresql/14', pg_lib=pg/'lib/x86_64-linux-gnu')
cluster = RepositoryCluster(args)
case = Acceptance(args, cluster, psycopg, database, transactions, repositories, application)
try:
    cluster.start()
    case.setup()
    case.case("atomic_credit_and_replay", case.atomic_credit_and_replay)
    print(json.dumps(case.report['cases']))
finally:
    try:
        for pool in case.pools:
            pool.close()
    finally:
        cluster.close()
        if cluster.root.exists():
            raise RuntimeError("fixture cleanup failed")

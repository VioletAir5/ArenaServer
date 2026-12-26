from argparse import Namespace
from pathlib import Path
import sys
sys.dont_write_bytecode=True
root=Path('/home/wzt/ArenaServer')
sys.path[:0]=[str(root),str(root/'tests/storage')]
from StorageMigrationTest import Cluster
from services.storage.assets import transfer, TransferRequest, TransferError
from uuid import uuid4
import psycopg
args=Namespace(pg_bin=root/'.cache/postgresql14/root/usr/lib/postgresql/14/bin', pg_share=root/'.cache/postgresql14/root/usr/share/postgresql/14', pg_lib=None)
c=Cluster(args)
try:
 c.start()
 for p in sorted((root/'services/storage/migrations').glob('*.up.sql')):
  c.sql(p.read_text(),single=True)
 c.sql((root/'services/storage/fixtures/seed.sql').read_text(),single=True)
 env=c.environment()
 def connect(): return psycopg.connect(host=env['PGHOST'],dbname=env['PGDATABASE'],user=env['PGUSER'],connect_timeout=2)
 request=TransferRequest(uuid4(),42,43,1,10)
 print(transfer(connect,request))
 print(transfer(connect,request))
 try: transfer(connect,TransferRequest(uuid4(),42,43,1,100000))
 except TransferError as e: print('rejected',e.category,e.attempts)
 print(c.sql('SELECT player_id,quantity,revision FROM arena.inventory WHERE item_id=1 ORDER BY player_id; SELECT count(*) FROM arena.asset_transfer;').stdout)
finally: c.close()

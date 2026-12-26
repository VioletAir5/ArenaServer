from pathlib import Path
p = Path('/home/wzt/ArenaServer/tests/storage/StorageMigrationTest.py')
s = p.read_text()
def swap(a, b):
    global s
    assert a in s, a
    s = s.replace(a,b)
swap('"outbox", "asset_transfer")', '"outbox", "asset_transfer", "asset_ledger", "outbox_delivery", "consumer_receipt", "settlement_reward_projection")')
swap('(5,4,3,5,6,11,4,2,0)', '(5,4,3,5,6,11,4,2,0,0,0,0,0)')
swap('value["version"] in (1,2)', 'value["version"] in (1,2,3)')
swap('head = "001_initial" if value["version"] == 1 else "002_asset_transfer"', 'head = {1: "001_initial", 2: "002_asset_transfer", 3: "003_settlement_outbox", None: "003_settlement_outbox"}[value["version"]]')
swap('atomic-across-002-001', 'atomic-across-003-002-001')
swap('("version","UPDATE public.arena_schema_migrations SET version=3 WHERE version=2;")', '("checksum-003","UPDATE public.arena_schema_migrations SET down_sha256=repeat(\'0\',64) WHERE version=3;"),\n            ("version","UPDATE public.arena_schema_migrations SET version=4 WHERE version=3;")')
swap("SELECT 3,'003_other'", "SELECT 4,'004_other'")
swap('for name in ("001_initial","002_asset_transfer"):', 'for name in ("001_initial","002_asset_transfer","003_settlement_outbox"):')
swap('version=2)', 'version=3)')
swap('001-to-002-preserves-data-and-history', '001-to-003-preserves-data-and-history')
swap('supported_migrations=[1,2]', 'supported_migrations=[1,2,3]')
anchor = '        command=[sys.executable,str(self.storage/"migrate.py"),"up"]'
addition = '''        with tempfile.TemporaryDirectory(prefix="arena-003-up-fault-") as directory:
            copy=Path(directory)/"storage"
            shutil.copytree(self.storage,copy)
            artifact=copy/"migrations"/"003_settlement_outbox.up.sql"
            artifact.write_bytes(artifact.read_bytes()+b"\\nSELECT 1/0;\\n")
            result=self.migrate("up",storage=copy,expected=2)
            require("22012" in result.stderr,"003 empty-database fault was not reached")
            self.same((self.schema(),self.catalog()),(empty_schema,empty_catalog),
                      "003 failure rolls back preceding 001 and 002 in the same up")
            self.report["migration_cases"].append("003-failure-rolls-back-001-002-in-same-up")
'''
swap(anchor, addition+anchor)
p.write_text(s)
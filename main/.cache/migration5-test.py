from pathlib import Path
p=Path('/home/wzt/ArenaServer/tests/storage/StorageMigrationTest.py');s=p.read_text()
def swap(a,b):
 global s
 assert a in s,a
 s=s.replace(a,b)
swap('value["version"] in (1,2,3,4)','value["version"] in (1,2,3,4,5)')
swap('4: "004_runtime_ids", None: "004_runtime_ids"','4: "004_runtime_ids", 5: "005_result_controls", None: "005_result_controls"')
swap('atomic-across-004-003-002-001','atomic-across-005-004-003-002-001')
swap('SET version=5 WHERE version=4','SET version=6 WHERE version=5')
swap("SELECT 5,'005_other'","SELECT 6,'006_other'")
swap('("checksum-004","UPDATE public.arena_schema_migrations SET down_sha256=repeat(\'0\',64) WHERE version=4;"),','("checksum-004","UPDATE public.arena_schema_migrations SET down_sha256=repeat(\'0\',64) WHERE version=4;"),\n            ("checksum-005","UPDATE public.arena_schema_migrations SET down_sha256=repeat(\'0\',64) WHERE version=5;"),')
swap('for name in ("001_initial","002_asset_transfer","003_settlement_outbox","004_runtime_ids"):','for name in ("001_initial","002_asset_transfer","003_settlement_outbox","004_runtime_ids","005_result_controls"):')
swap('("_one","_two","_three")[prefix-1]', '("_one","_two","_three","_four")[prefix-1]')
swap('names={2:"002_asset_transfer",3:"003_settlement_outbox"}', 'names={2:"002_asset_transfer",3:"003_settlement_outbox",4:"004_runtime_ids"}')
swap('{1:"002_asset_transfer",2:"003_settlement_outbox",3:"004_runtime_ids"}[prefix]', '{1:"002_asset_transfer",2:"003_settlement_outbox",3:"004_runtime_ids",4:"005_result_controls"}[prefix]')
swap('version=4)', 'version=5)')
swap('for prefix in (1,2,3):', 'for prefix in (1,2,3,4):')
swap('supported_migrations=[1,2,3,4]', 'supported_migrations=[1,2,3,4,5]')
swap('prefix-to-004-preserves-data-and-history', 'prefix-to-005-preserves-data-and-history')
anchor='        command=[sys.executable,str(self.storage/"migrate.py"),"up"]'
addition='''        with tempfile.TemporaryDirectory(prefix="arena-005-up-fault-") as directory:
            copy=Path(directory)/"storage"
            shutil.copytree(self.storage,copy)
            artifact=copy/"migrations"/"005_result_controls.up.sql"
            artifact.write_bytes(artifact.read_bytes()+b"\\nSELECT 1/0;\\n")
            result=self.migrate("up",storage=copy,expected=2)
            require("22012" in result.stderr,"005 empty-database fault was not reached")
            self.same((self.schema(),self.catalog()),(empty_schema,empty_catalog),
                      "005 failure rolls back preceding 001..004 in the same up")
            self.report["migration_cases"].append("005-failure-rolls-back-001-004-in-same-up")
'''
swap(anchor,addition+anchor)
p.write_text(s)
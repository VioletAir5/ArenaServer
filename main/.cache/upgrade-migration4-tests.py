from pathlib import Path
p=Path('/home/wzt/ArenaServer/tests/storage/StorageMigrationTest.py')
s=p.read_text()
def swap(a,b):
    global s
    assert a in s,a
    s=s.replace(a,b)
swap('"consumer_receipt", "settlement_reward_projection")','"consumer_receipt", "settlement_reward_projection", "runtime_ids")')
swap('(5,4,3,5,6,11,4,2,0,0,0,0,0)', '(5,4,3,5,6,11,4,2,0,0,0,0,0,1)')
swap('value["version"] in (1,2,3)', 'value["version"] in (1,2,3,4)')
swap('3: "003_settlement_outbox", None: "003_settlement_outbox"', '3: "003_settlement_outbox", 4: "004_runtime_ids", None: "004_runtime_ids"')
swap('atomic-across-003-002-001','atomic-across-004-003-002-001')
swap('SET version=4 WHERE version=3','SET version=5 WHERE version=4')
swap("SELECT 4,'004_other'", "SELECT 5,'005_other'")
swap('("checksum-003","UPDATE public.arena_schema_migrations SET down_sha256=repeat(\'0\',64) WHERE version=3;"),','("checksum-003","UPDATE public.arena_schema_migrations SET down_sha256=repeat(\'0\',64) WHERE version=3;"),\n            ("checksum-004","UPDATE public.arena_schema_migrations SET down_sha256=repeat(\'0\',64) WHERE version=4;"),')
swap('for name in ("001_initial","002_asset_transfer","003_settlement_outbox"):', 'for name in ("001_initial","002_asset_transfer","003_settlement_outbox","004_runtime_ids"):')
swap('def legacy_prefix(self):', 'def legacy_prefix(self, prefix=1):')
swap('db="arena_legacy_upgrade"','db="arena_legacy_upgrade"+("_one","_two","_three")[prefix-1]')
anchor='        self.cluster.sql(legacy,db,single=True)'
addition='''        names={2:"002_asset_transfer",3:"003_settlement_outbox"}
        for version in range(2,prefix+1):
            name=names[version]
            up_artifact=self.storage/"migrations"/(name+".up.sql")
            down_artifact=self.storage/"migrations"/(name+".down.sql")
            legacy += up_artifact.read_text()+("INSERT INTO public.arena_schema_migrations "
                "(version,name,up_sha256,down_sha256) VALUES("
                +str(version)+",'"+name+"','"+hashlib.sha256(up_artifact.read_bytes()).hexdigest()
                +"','"+hashlib.sha256(down_artifact.read_bytes()).hexdigest()+"');")
'''
# The second legacy replay must use the same SQL, not append migrations twice.
assert s.count(anchor)==2
s=s.replace(anchor,addition+anchor,1)
swap('self.migrate("status",db,changed=False,version=1)','self.migrate("status",db,changed=False,version=prefix)')
swap('artifact=copy/"migrations"/"002_asset_transfer.up.sql"\n            artifact.write_bytes', 'next_name={1:"002_asset_transfer",2:"003_settlement_outbox",3:"004_runtime_ids"}[prefix]\n            artifact=copy/"migrations"/(next_name+".up.sql")\n            artifact.write_bytes')
swap('row["version"]==1]', 'row["version"]<=prefix]')
swap('version=3)', 'version=4)')
swap('self.legacy_prefix()','for prefix in (1,2,3):\n            self.legacy_prefix(prefix)')
swap('supported_migrations=[1,2,3]', 'supported_migrations=[1,2,3,4]')
swap('001-to-003-preserves-data-and-history','prefix-to-004-preserves-data-and-history')
anchor='        command=[sys.executable,str(self.storage/"migrate.py"),"up"]'
addition='''        with tempfile.TemporaryDirectory(prefix="arena-004-up-fault-") as directory:
            copy=Path(directory)/"storage"
            shutil.copytree(self.storage,copy)
            artifact=copy/"migrations"/"004_runtime_ids.up.sql"
            artifact.write_bytes(artifact.read_bytes()+b"\\nSELECT 1/0;\\n")
            result=self.migrate("up",storage=copy,expected=2)
            require("22012" in result.stderr,"004 empty-database fault was not reached")
            self.same((self.schema(),self.catalog()),(empty_schema,empty_catalog),
                      "004 failure rolls back preceding 001..003 in the same up")
            self.report["migration_cases"].append("004-failure-rolls-back-001-003-in-same-up")
'''
swap(anchor,addition+anchor)
p.write_text(s)
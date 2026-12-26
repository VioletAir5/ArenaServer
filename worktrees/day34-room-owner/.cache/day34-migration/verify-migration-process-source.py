from pathlib import Path
import hashlib,json,subprocess,sys
root=Path.cwd();path=root/'tests/lobby/RoomMigrationProcessTest.py';source=path.read_bytes()
compile(source,str(path),'exec')
assert all(line.rstrip()==line for line in source.decode().splitlines())
prior=json.loads((root/'.cache/day34-migration/fixture-python-proof.json').read_text())
unchanged=all(hashlib.sha256((root/name).read_bytes()).hexdigest()==sha for name,sha in prior['source_sha256'].items())
assert unchanged,'frozen eleven files changed'
r=subprocess.run([sys.executable,'-B',str(path),'--self-test'],text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=10)
log=root/'.cache/day34-migration/migration-process-checker-unit.log';log.write_text(r.stdout)
proof=dict(source_sha256=hashlib.sha256(source).hexdigest(),source_bytes=len(source),syntax_passed=True,
           frozen_eleven_unchanged=unchanged,self_test_exit_code=r.returncode,self_test=json.loads(r.stdout),
           log=str(log),log_sha256=hashlib.sha256(log.read_bytes()).hexdigest(),business_processes_started=0,
           real_migrations_run=0,builds_run=False)
out=root/'.cache/day34-migration/migration-process-source-proof.json';out.write_text(json.dumps(proof,indent=2)+'\n')
print(json.dumps(proof));raise SystemExit(r.returncode)
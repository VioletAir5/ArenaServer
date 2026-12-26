from pathlib import Path
import ast,json,hashlib,subprocess,sys
root=Path.cwd();source=root/'tests/lobby/RoomMigrationProcessTest.py';ast.parse(source.read_text())
run=subprocess.run([sys.executable,str(source),'--self-test'],text=True,capture_output=True,check=True)
checks=json.loads(run.stdout)
assert checks['checker_unit_passed']==7 and checks['renewal_helper_checks']==6 and checks['business_processes_started']==0
sys.path.insert(0,str(root/'tests/lobby'))
from RoomMigrationProcessTest import arguments
assert arguments(['--self-test']).count==1000
result=dict(passed=True,syntax_valid=True,default_room_denominator=1000,production_token_lifetime_seconds=300,p99_limit_ms=2000,self_test=checks,source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),business_verification='not run; waiting sole-process acceptance slot')
out=root/'.cache/day34-migration/renewal-source-proof.json';out.write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
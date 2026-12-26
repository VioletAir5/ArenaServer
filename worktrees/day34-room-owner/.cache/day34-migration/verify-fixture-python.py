from pathlib import Path
import hashlib,json,subprocess,sys,time
root=Path.cwd()
files=['tools/runtime/RunServices.py','tests/lobby/ServiceStackFixture.py','tests/lobby/ServiceSupervisorTest.py','tests/lobby/SupervisedProcessIntegrationTest.py','tests/lobby/ServiceRestartAcceptanceTest.py','tests/lobby/LobbyProcessIntegrationTest.py','tests/lobby/ServiceBoundaryProcessTest.py','tests/storage/PersistentGatewayTest.py','tests/runtime/ConfigDiscoveryIntegrationTest.py','tests/room/FullJourneyIntegrationTest.py','tests/gateway/net/ApplicationLifecycleIntegrationTest.py']
source={name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in files}
for name in files:compile(Path(name).read_bytes(),name,'exec')
checks=[]
for label,command in [
 ('supervisor_unit',[sys.executable,'-B','tests/lobby/ServiceSupervisorTest.py','--repo-root',str(root)]),
 ('journal_parser_unit',[sys.executable,'-B','.cache/day34-migration/fixture-parser-unit.py']),
 ('fixture_environment_unit',[sys.executable,'-B','.cache/day34-migration/fixture-env-unit.py'])]:
 start=time.monotonic();result=subprocess.run(command,cwd=root,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60)
 path=root/'.cache/day34-migration'/('fixture-final-'+label+'.log');path.write_text(result.stdout)
 checks.append(dict(name=label,exit_code=result.returncode,elapsed_seconds=time.monotonic()-start,log=str(path),log_sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
 print(json.dumps(checks[-1]),flush=True)
 if result.returncode:print(result.stdout);break
assert source=={name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in files},'source changed during unit proof'
proof=dict(source_sha256=source,compiled_python_files=len(files),checks=checks,
           passed=len(checks)==3 and all(x['exit_code']==0 for x in checks),
           business_process_tests_run=False,builds_run=False)
path=root/'.cache/day34-migration/fixture-python-proof.json';path.write_text(json.dumps(proof,indent=2)+'\n')
print(json.dumps(dict(passed=proof['passed'],proof=str(path),proof_sha256=hashlib.sha256(path.read_bytes()).hexdigest())))
raise SystemExit(0 if proof['passed'] else 1)
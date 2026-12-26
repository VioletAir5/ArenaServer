from pathlib import Path
import subprocess,json,time
root=Path.cwd();out=root/'.cache/day34-storage';cmd=['cmake','-S','.','-B','build','-DARENA_ENABLE_RPC_TESTS=ON','-DARENA_ENABLE_POSTGRES_TESTS=ON','-DARENA_RUNTIME_TEST_PYTHON=/home/wzt/ArenaServer/.cache/storage-venv/bin/python'];log=out/'enable-rpc-configure.log';start=time.monotonic()
with log.open('w') as f: status=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT).returncode
report={'argv':cmd,'exit':status,'seconds':time.monotonic()-start};print(log.read_text()[-2000:]);
if status==0:
 data=subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True);(out/'inventory-after-rpc-configure.json').write_text(data);before={t['name'] for t in json.loads((out/'inventory-before-rpc-configure.json').read_text())['tests']};after={t['name'] for t in json.loads(data)['tests']};report.update(before_count=len(before),after_count=len(after),added=sorted(after-before),removed=sorted(before-after))
(out/'enable-rpc-configure.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2));raise SystemExit(status)
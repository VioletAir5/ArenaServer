from pathlib import Path
import json,subprocess,sys,hashlib
root=Path('/home/wzt/ArenaServer')
base=[sys.executable,str(root/'tests/shared/clock/RunWithClock.py'),'--clock-shim',str(root/'build/tests/shared/clock/libarena_test_clock.so'),'--',str(root/'.cache/storage-venv/bin/python')]
subprocess.run(base+[str(root/'.cache/day31-outbox-clock-green.py')],check=True)
p=root/'build/tests/storage/day31-outbox-clock-green.json'
r=json.loads(p.read_text())
r['source_sha256']={str(v):hashlib.sha256((root/v).read_bytes()).hexdigest() for v in map(Path,['services/storage/server.py','services/storage/outbox.py','tests/storage/StorageRpcTest.py'])}
p.write_text(json.dumps(r,indent=2)+'\n')
assert r.get('passed') is True and len(r['cases'])==9,r
print('Controlled private-PG realtime-backstep with common-origin fixture: PASS (9 groups)',flush=True)
subprocess.run(['ctest','--test-dir',str(root/'build'),'-R','^StorageRpcAcceptance$','--output-on-failure'],check=True)
from pathlib import Path
import subprocess,time,json,hashlib
out=Path('.cache/gateway-startup-lifetime');cmd=['cmake','--build','build','--target','ArenaServer','-j2'];files=['services/gateway/app/main.cpp','tests/gateway/net/ApplicationLifecycleIntegrationTest.py']
def manifest():return {p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files}
before=manifest();t=time.monotonic()
with (out/'build-green.log').open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=180)
after=manifest();(out/'build-green.json').write_text(json.dumps({'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t,'before':before,'after':after,'source_stable':before==after},indent=2));print(r.returncode,(out/'build-green.log').read_text()[-1800:])

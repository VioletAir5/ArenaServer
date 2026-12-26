from pathlib import Path
import subprocess,time,json,hashlib
out=Path('.cache/gateway-ready-publication');cmd=['cmake','--build','build','--parallel','2'];files=['services/gateway/src/net/LobbyClient.cpp','tests/gateway/net/RemoteLobbyTest.cpp']
def manifest():return {p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files}
before=manifest();t=time.monotonic()
with (out/'full-build.log').open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=420)
after=manifest();(out/'full-build.json').write_text(json.dumps({'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t,'before':before,'after':after,'source_stable':before==after},indent=2));print(r.returncode,(out/'full-build.log').read_text()[-2200:])

from pathlib import Path
p=Path('services/gateway/app/main.cpp');s=p.read_text();needle='    std::unique_ptr<GatewayLobbyRuntime> remoteRuntime;\n';assert s.count(needle)==1;s=s.replace(needle,'');marker='    std::shared_ptr<arena::runtime::RuntimeControl> control;';assert marker in s;s=s.replace(marker,'''    // The executor must outlive every passive client and control/route callback,
    // including early configuration failures and exception unwinding.
    std::unique_ptr<GatewayLobbyRuntime> remoteRuntime;
'''+marker);p.write_text(s)
p=Path('.cache/gateway_startup_lifecycle.py');s=p.read_text().replace("stem='lifecycle-invalid-red'","stem='lifecycle-invalid-green'");p.write_text(s)
Path('.cache/gateway_startup_build.py').write_text('''from pathlib import Path
import subprocess,time,json,hashlib
out=Path('.cache/gateway-startup-lifetime');cmd=['cmake','--build','build','--target','ArenaServer','-j2'];files=['services/gateway/app/main.cpp','tests/gateway/net/ApplicationLifecycleIntegrationTest.py']
def manifest():return {p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files}
before=manifest();t=time.monotonic()
with (out/'build-green.log').open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=180)
after=manifest();(out/'build-green.json').write_text(json.dumps({'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t,'before':before,'after':after,'source_stable':before==after},indent=2));print(r.returncode,(out/'build-green.log').read_text()[-1800:])
''')
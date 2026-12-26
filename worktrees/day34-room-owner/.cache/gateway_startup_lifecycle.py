from pathlib import Path
import subprocess,time,json,os,hashlib
out=Path('.cache/gateway-startup-lifetime');stem='lifecycle-invalid-green'
cmd=['python3','tests/shared/clock/RunWithClock.py','--clock-shim','build/tests/shared/clock/libarena_test_clock.so','--sanitizer-binary','build/services/gateway/app/ArenaServer','--','python3','tests/gateway/net/ApplicationLifecycleIntegrationTest.py','build/services/gateway/app/ArenaServer','invalid']
files=['services/gateway/app/main.cpp','tests/gateway/net/ApplicationLifecycleIntegrationTest.py']
def manifest():return {p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files}
before=manifest();t=time.monotonic()
with (out/(stem+'.log')).open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'},timeout=30)
after=manifest();(out/(stem+'.json')).write_text(json.dumps({'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t,'before':before,'after':after,'source_stable':before==after},indent=2));print(stem,r.returncode,(out/(stem+'.log')).read_text()[-1800:])

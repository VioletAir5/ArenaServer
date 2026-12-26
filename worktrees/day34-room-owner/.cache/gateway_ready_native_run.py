from pathlib import Path
import subprocess,time,json,os,hashlib,xml.etree.ElementTree as ET
out=Path('.cache/gateway-ready-publication');files=['services/gateway/src/net/LobbyClient.cpp','tests/gateway/net/RemoteLobbyTest.cpp']
def manifest():return {p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files}
cmd=['python3','tests/shared/clock/RunWithClock.py','--clock-shim','build/tests/shared/clock/libarena_test_clock.so','--sanitizer-binary','build/tests/arena_tests','--','build/tests/arena_tests','--gtest_filter=RemoteLobby*','--gtest_output=xml:'+str(out/'native-remote.xml')]
before=manifest();t=time.monotonic()
with (out/'native-remote.log').open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=40,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'})
after=manifest();xml=ET.parse(out/'native-remote.xml').getroot();result={'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t,'before':before,'after':after,'source_stable':before==after,'junit':xml.attrib}
(out/'native-remote.json').write_text(json.dumps(result,indent=2));print({k:v for k,v in result.items() if k not in ['command','before','after']});print((out/'native-remote.log').read_text()[-6500:])
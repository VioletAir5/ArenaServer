from pathlib import Path
import subprocess,json,time,hashlib,os,xml.etree.ElementTree as ET
out=Path('.cache/gateway-ready-publication');stem='full-discovery'
files=['services/gateway/app/main.cpp','services/gateway/src/net/LobbyClient.cpp','tests/gateway/net/RemoteLobbyTest.cpp','tests/gateway/net/ApplicationLifecycleIntegrationTest.py','tests/runtime/ConfigDiscoveryIntegrationTest.py']
def manifest():return {p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files}
cmd=['python3','tests/shared/clock/RunWithClock.py','--clock-shim','build/tests/shared/clock/libarena_test_clock.so','--sanitizer-binary','build/services/gateway/app/ArenaServer','--','ctest','--test-dir','build','-R','^(ApplicationLifecycle_invalid|RuntimeConfigDiscovery)$','--output-on-failure','--output-junit',str((out/(stem+'.xml')).resolve())]
before=manifest();t=time.monotonic()
with (out/(stem+'.log')).open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=290,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'})
after=manifest();xml=ET.parse(out/(stem+'.xml')).getroot();result={'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t,'before':before,'after':after,'source_stable':before==after,'junit':xml.attrib,'accepted':r.returncode==0 and int(xml.attrib['tests'])==2 and int(xml.attrib.get('failures',0))==0 and before==after}
(out/(stem+'.json')).write_text(json.dumps(result,indent=2));print(json.dumps({k:v for k,v in result.items() if k not in ['before','after','command']},indent=2));print((out/(stem+'.log')).read_text()[-6000:])
import shutil
report=Path('build/tests/runtime/config-discovery-report.json')
if report.exists():shutil.copyfile(report,out/'full-discovery-report.json')
listing=subprocess.run(['ctest','--test-dir','build','-N'],capture_output=True,text=True,timeout=15)
(out/'inventory.log').write_text(listing.stdout+listing.stderr)
print((listing.stdout+listing.stderr).splitlines()[-1])

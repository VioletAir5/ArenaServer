from pathlib import Path
p=Path('.cache/gateway_startup_regression.py');s=p.read_text();s=s.replace("out=Path('.cache/gateway-startup-lifetime');stem='normal-regression'","out=Path('.cache/gateway-ready-publication');stem='full-discovery'");s=s.replace("'services/gateway/app/main.cpp','tests/gateway/net/ApplicationLifecycleIntegrationTest.py','tests/runtime/ConfigDiscoveryIntegrationTest.py'","'services/gateway/app/main.cpp','services/gateway/src/net/LobbyClient.cpp','tests/gateway/net/RemoteLobbyTest.cpp','tests/gateway/net/ApplicationLifecycleIntegrationTest.py','tests/runtime/ConfigDiscoveryIntegrationTest.py'")
s+='''\nimport shutil
report=Path('build/tests/runtime/config-discovery-report.json')
if report.exists():shutil.copyfile(report,out/'full-discovery-report.json')
listing=subprocess.run(['ctest','--test-dir','build','-N'],capture_output=True,text=True,timeout=15)
(out/'inventory.log').write_text(listing.stdout+listing.stderr)
print((listing.stdout+listing.stderr).splitlines()[-1])
'''
Path('.cache/gateway_ready_discovery_run.py').write_text(s)
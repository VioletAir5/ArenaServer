from pathlib import Path
p=Path('.cache/day34-real/run-normal-full.py');s=p.read_text()
s=s.replace("'normal-full-'","'polling-ordinary-'")
needle="expected={t['name'] for t in inv['tests']};"
assert s.count(needle)==1
s=s.replace(needle,"inv['tests']=[t for t in inv['tests'] if t['name'] in {'PersistentGatewayJourney','RuntimeConfigDiscovery'}]\n"+needle)
start=s.index("required={'InternalRpcBoundary'")
end=s.index("\ncache=",start)
s=s[:start]+"required={'PersistentGatewayJourney','RuntimeConfigDiscovery'}"+s[end:]
s=s.replace("len(inv['tests']) != 1068","len(inv['tests']) != 2")
s=s.replace("cmd=['ctest','--test-dir','build','--output-on-failure'","cmd=['ctest','--test-dir','build','-R','^(PersistentGatewayJourney|RuntimeConfigDiscovery)$','--output-on-failure'")
s=s.replace("starting='fullnormalctest'","starting='ordinary-complete-two-tests-after-business-polling-fix'")
Path('.cache/day34-real/run-polling-ordinary.py').write_text(s)

from pathlib import Path
import hashlib, json, subprocess, sys
main=Path('/home/wzt/ArenaServer');root=main/'.cache/worktrees/day32-config'
sys.path.insert(0,str(root));sys.path.insert(0,str(root/'tests/shared/runtime'))
from ConfigParityTest import fixtures
from shared.runtime.config import ConfigSnapshot,ConfigError
from shared.runtime.protocol import Protocol
protocol=Protocol(root/'build/shared/generated/rpc.desc')
probe=root/'build/tests/runtime/arena_runtime_config_probe'
report={'cases':[],'mismatches':[],'native_probe_sha256':hashlib.sha256(probe.read_bytes()).hexdigest()}
for name,text,expected in fixtures():
    r=subprocess.run([str(probe)],input=text,text=True,capture_output=True,timeout=5)
    assert r.returncode==0,(name,r.stderr)
    native=json.loads(r.stdout)
    try:py=ConfigSnapshot.parse(protocol,text);accepted=True
    except ConfigError:accepted=False
    case={'name':name,'expected':expected,'native_accepted':native['accepted'],'python_accepted':accepted}
    report['cases'].append(case)
    if native['accepted']!=accepted or accepted!=expected:report['mismatches'].append(case)
(main/'.cache/day32-parity-matrix-report.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({'case_count':len(report['cases']),'mismatches':report['mismatches']},indent=2))
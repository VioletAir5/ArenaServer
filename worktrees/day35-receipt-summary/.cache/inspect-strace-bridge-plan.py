from pathlib import Path
import json
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=r/'.cache/day35-observability/collector-real-bridge-f0ba'
for name in ['plan.json','bridge.py','build-20261105-223342/evidence.json','run-20261105-223409/evidence.json']:
 p=c/name;print('\nFILE',p)
 if p.suffix=='.py':print(p.read_text())
 else:
  d=json.loads(p.read_text());print('KEYS',list(d))
  if name=='plan.json':print(json.dumps(d,indent=2)[:5000])
  else:
   for k,v in d.items():
    if k not in ['before','after','parent_artifacts','headers','source_sha256','source_before','artifacts_before','inputs_before','inherited_preflight','source_and_artifacts_before','source_and_artifacts_after','inherited']:
     text=json.dumps(v);print(k,text[:1800])
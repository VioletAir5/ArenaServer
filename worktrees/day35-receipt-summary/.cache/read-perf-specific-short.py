from pathlib import Path
import json
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observability/perf-owner-f0ba-direct/sample-20261105-232149/specific-parent-stacks.json');d=json.loads(p.read_text())
for k,v in d.items():print(k,json.dumps({x:y for x,y in v.items() if x!='examples'},indent=2))
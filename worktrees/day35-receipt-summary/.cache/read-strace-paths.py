from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=r/'.cache/day35-observability/collector-real-bridge-f0ba/collector-real-bridge.cpp'
for i,s in enumerate(p.read_text().splitlines()):
 if any(x in s for x in ['.directory','openWorker','room-a','room-b','run_directory']):print(i+1,s)
c=r/'.cache/day35-observability/collector-real-bridge-f0ba/run-20261105-223409/state'
for p in c.rglob('*'):
 if p.is_dir():print('DIR',p.relative_to(c))
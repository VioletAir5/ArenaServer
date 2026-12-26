from pathlib import Path
import json
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for p in (r/'.cache').glob('**/run-smoke-20261105-234325'):
 print('RUN',p);print('FILES',[(x.name,x.stat().st_size) for x in p.iterdir() if x.is_file()])
for p in (r/'.cache').glob('**/supervised-smoke-20261105-234324'):
 print('SUPERVISED',p);print('FILES',[(x.name,x.stat().st_size) for x in p.iterdir() if x.is_file()])
for p in (r/'.cache').glob('**/*managed*entry*.cpp'):
 print('SOURCE',p)
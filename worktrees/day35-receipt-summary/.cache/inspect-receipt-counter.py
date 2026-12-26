from pathlib import Path
import hashlib,json
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for rel,start,end in [('services/lobby/src/RoomCoordinator.cpp',595,650),('tests/lobby/RoomCoordinatorTest.cpp',2820,2900)]:
 p=root/rel;s=p.read_text();print(rel,hashlib.sha256(p.read_bytes()).hexdigest());print('\n'.join(f'{i+1}: {x}' for i,x in enumerate(s.splitlines()) if start<=i+1<=end))
for p in sorted((root/'.cache/day35-observability').glob('**/plan.json')):
 if any(x in str(p) for x in ['publication-wake','co-work-view','receipt']):print('PLAN',p)
from pathlib import Path
import json
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for rel,a,b in [('services/lobby/include/lobby/AckLatencyHistogram.h',1,235),('services/lobby/src/LobbyAuthority.cpp',1715,1775),('services/lobby/src/LobbyAuthority.cpp',2570,2730),('services/lobby/src/RoomCoordinator.cpp',1660,1810),('services/lobby/include/lobby/LobbyAuthority.h',48,70),('services/lobby/src/LobbyService.cpp',2635,2685)]:
 p=r/rel;print('\nFILE',rel);print('\n'.join(f'{i+1}:{s}' for i,s in enumerate(p.read_text().splitlines()) if a<=i+1<=b))
for rel in ['.cache/day35-observability/collector-real-bridge-47eda/run-20261105-205505','.cache/day35-observability/collector-real-bridge/run-20261105-195454']:
 p=r/rel;print('\nRUN_FILES',rel,[x.name for x in p.iterdir() if x.is_file()])
 for q in p.glob('*.log'):
  if q.stat().st_size<15000:print(q.name,q.read_text()[:4500])
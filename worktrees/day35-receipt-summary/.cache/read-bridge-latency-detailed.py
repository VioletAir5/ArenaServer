from pathlib import Path
import json
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
def show(rel,a,b):
 p=r/rel;print('\nFILE',rel,a,b);print('\n'.join(f'{i+1}:{s}' for i,s in enumerate(p.read_text().splitlines()) if a<=i+1<=b))
for spec in [('services/room/worker/src/RoomWorker.cpp',250,370),('services/room/worker/src/RoomWorker.cpp',1150,1405),('services/lobby/include/lobby/RoomCoordinator.h',24,95),('services/lobby/src/RoomCoordinator.cpp',2350,2535),('services/lobby/src/LobbyAuthority.cpp',1490,1565),('services/lobby/src/LobbyAuthority.cpp',1685,1840),('services/lobby/src/LobbyAuthority.cpp',3040,3095),('services/lobby/src/LobbyAuthority.cpp',3310,3390)]:show(*spec)
for p in r.glob('shared/**/AtomicJournal.cpp'):print('JOURNAL',p)
for p in r.glob('services/room/**/*Mailbox*'):print('MAILBOX',p)
c=r/'.cache/day35-observability/collector-real-bridge-47eda'
print('BRIDGE_FILES',[p.name for p in c.iterdir() if p.is_file()])
for name in ['plan.json','run-20261105-205505/final-summary.json']:
 print('\nCACHE',name);print((c/name).read_text()[:9500])
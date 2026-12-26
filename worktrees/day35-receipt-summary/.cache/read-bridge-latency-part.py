from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for rel,a,b in [('services/lobby/src/RoomCoordinator.cpp',2340,2505),('services/lobby/src/LobbyAuthority.cpp',1490,1565),('services/lobby/src/LobbyAuthority.cpp',1800,1840),('services/lobby/src/LobbyAuthority.cpp',3050,3085)]:
 print('\nFILE',rel);print('\n'.join(f'{i+1}:{s}' for i,s in enumerate((r/rel).read_text().splitlines()) if a<=i+1<=b))
print('\nSEARCH_WORKER_AND_RUNTIME')
for p in [r/'services/room/worker/include/room/RoomWorker.h',*(r/'services/room').glob('**/*.[ch]pp'),*(r/'services/room').glob('**/*.h')]:
 if 'build' in str(p):continue
 hits=[(i+1,s) for i,s in enumerate(p.read_text().splitlines()) if any(x in s for x in ['quantum','maxOperations','maxMessagesPer','tickHz','tickInterval','TickInterval','tickRate','milliseconds(50)','milliseconds{50}','sleep_for','readinessPoll'])]
 if hits:print(p.relative_to(r),hits[:30])
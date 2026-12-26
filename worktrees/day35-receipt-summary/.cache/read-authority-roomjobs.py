from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=r/'services/lobby/src/LobbyAuthority.cpp';lines=p.read_text().splitlines()
for a,b in [(3052,3200),(3900,4080)]:
 print('\nLINES',a,b);print('\n'.join(f'{i+1}:{s}' for i,s in enumerate(lines) if a<=i+1<=b))
for i,s in enumerate(lines):
 if any(x in s for x in ['roomDueThrough =','roomDueThrough','roomSequence =','lastRoomSequence','roomJobs.push','void enqueue']):print('HIT',i+1,s)
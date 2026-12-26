from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=r/'services/lobby/src/LobbyAuthority.cpp';lines=p.read_text().splitlines()
for i,s in enumerate(lines):
 if any(x in s for x in ['bool validMetadata','validMetadata(','freezeRooms(','projectImages(','void validateFrozen']):print('ANCHOR',i+1,s)
for a,b in [(285,570),(2280,2435)]:
 print('\nLINES',a,b);print('\n'.join(f'{i+1}:{s}' for i,s in enumerate(lines) if a<=i+1<=b))
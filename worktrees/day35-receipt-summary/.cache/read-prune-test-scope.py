from pathlib import Path
import subprocess
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');target=r.parent/'day35-prune-fairness';print('TARGET_EXISTS',target.exists());print('HEAD',subprocess.check_output(['git','rev-parse','HEAD'],cwd=r,text=True).strip())
for rel in ['services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp']:
 p=r/rel;print('PATH',p,p.exists())
p=r/'tests/lobby/RoomCoordinatorTest.cpp';lines=p.read_text().splitlines()
for i,s in enumerate(lines):
 if 'authorityIo' in s or 'driveAuthority' in s or 'config.probe =' in s:print('ANCHOR',i+1,s)
for a,b in [(2500,2640),(2890,3050)]:print('\nLINES',a,b);print('\n'.join(f'{i+1}:{s}' for i,s in enumerate(lines) if a<=i+1<=b))
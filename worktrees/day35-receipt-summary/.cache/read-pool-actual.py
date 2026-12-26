from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for rel,a,b in [('shared/include/concurrent/ThreadPool.h',85,125),('shared/src/concurrent/ThreadPool.cpp',88,115),('shared/include/concurrent/BlockingQueue.h',1,180)]:
 p=r/rel
 if not p.exists():print('MISSING',rel);continue
 print('\nFILE',rel);print('\n'.join(f'{i+1}:{s}' for i,s in enumerate(p.read_text().splitlines()) if a<=i+1<=b))
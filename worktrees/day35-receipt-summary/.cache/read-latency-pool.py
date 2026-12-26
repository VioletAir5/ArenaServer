from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for p in r.glob('**/*ThreadPool*'):
 if any(x in str(p.relative_to(r)).split('/') for x in ['.cache','build','build-release','build-asan','build-tsan','.git']):continue
 print('POOL',p.relative_to(r))
 if p.is_file() and p.suffix in ['.h','.cpp']:
  for i,s in enumerate(p.read_text().splitlines()):
   if any(x in s for x in ['wait','notify','sleep','submit','shutdown','queue','for (','while (']):print(f'{i+1}:{s}')
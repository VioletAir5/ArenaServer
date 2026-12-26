from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for p in (root/'build/tests/lobby').glob('*coordinator*tests.cmake'):
 print(p)
 lines=p.read_text().splitlines()
 for i,line in enumerate(lines):
  if 'UnrelatedWalKeepsReceipt' in line:print(line)
for p in [root/'tests/lobby/CMakeLists.txt',root/'cmake/RunWithClock.cmake']:
 if p.exists():
  print('FILE',p)
  for i,line in enumerate(p.read_text().splitlines()):
   if any(x in line for x in ['CLOCK','Clock','clock','coordinator_tests','TIMEOUT']):print(i+1,line)
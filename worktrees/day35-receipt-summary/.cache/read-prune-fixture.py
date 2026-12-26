from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');lines=(r/'tests/lobby/RoomCoordinatorTest.cpp').read_text().splitlines()
for a,b in [(38,200),(2735,2822)]:print('\nLINES',a,b);print('\n'.join(f'{i+1}:{s}' for i,s in enumerate(lines) if a<=i+1<=b))
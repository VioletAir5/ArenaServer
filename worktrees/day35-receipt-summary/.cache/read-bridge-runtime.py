from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for rel in ['services/room/src/RoomRuntime.cpp','services/room/src/RoomMailbox.cpp','services/room/include/room/RoomMailbox.h','services/lobby/src/RoomService.cpp','services/lobby/include/lobby/RoomService.h']:
 p=r/rel
 if not p.exists():print('MISSING',rel);continue
 print('\nHITS',rel)
 for i,s in enumerate(p.read_text().splitlines()):
  if any(x in s for x in ['step(','tickInterval','tickDue','timer','sleep','pump','schedule','drain','20','50','Mailbox']):print(f'{i+1}:{s}')
for p in r.glob('services/room/**/*Runtime*'):print('RUNTIME',p.relative_to(r))
for p in r.glob('shared/include/**/*AtomicJournal*'):print('JOURNAL_HEADER',p.relative_to(r))
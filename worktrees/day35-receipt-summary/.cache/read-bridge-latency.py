from pathlib import Path
import subprocess,json
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
print('HEAD',subprocess.check_output(['git','rev-parse','HEAD'],cwd=r,text=True).strip())
patterns=['class Mailbox','struct Mailbox','quantum','pump(','schedule(','readyPoll','readinessPoll','run_for','sleep_for','coordinatorPoll','poll{','milliseconds','fdatasync','AutoAck','autoTick','onAutoAck']
paths=['services/room/worker/src/RoomWorker.cpp','services/room/worker/include/room/RoomWorker.h','services/lobby/src/RoomCoordinator.cpp','services/lobby/include/lobby/RoomCoordinator.h','services/lobby/src/LobbyAuthority.cpp','services/lobby/include/lobby/LobbyAuthority.h','shared/src/storage/AtomicJournal.cpp']
for rel in paths:
 p=r/rel
 if not p.exists(): print('MISSING',rel);continue
 print('\nFILE',rel)
 for i,line in enumerate(p.read_text().splitlines()):
  if any(x in line for x in patterns):print(f'{i+1}:{line}')
print('\nBRIDGE_PATHS')
for p in (r/'.cache/day35-observability').glob('**/*'):
 if 'bridge' in str(p).lower() and p.name in ['plan.json','bridge.cpp','bridge.py','evidence.json','terminal-summary.json','final-summary.json']:print(p)
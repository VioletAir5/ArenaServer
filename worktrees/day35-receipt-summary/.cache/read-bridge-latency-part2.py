from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for rel,a,b in [('services/room/worker/include/room/RoomWorker.h',25,135),('services/room/worker/src/RoomWorker.cpp',880,980),('services/room/worker/src/RoomWorker.cpp',1020,1150),('services/room/worker/src/RoomWorker.cpp',1420,1610),('services/lobby/src/RoomCoordinator.cpp',850,1010),('shared/src/persistence/AtomicJournal.cpp',570,760)]:
 print('\nFILE',rel);print('\n'.join(f'{i+1}:{s}' for i,s in enumerate((r/rel).read_text().splitlines()) if a<=i+1<=b))
p=r/'.cache/day35-observability/collector-real-bridge-47eda/collector-real-bridge.cpp';print('\nHELPER_HITS',p)
for i,s in enumerate(p.read_text().splitlines()):
 if any(x in s for x in ['sleep_for','run_for','poll','readinessPoll','autoTicks','onAutoAck','computeThreads','synchronize','while','pump()']):print(f'{i+1}:{s}')
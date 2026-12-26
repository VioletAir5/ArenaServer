from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for rel,patterns in [('shared/src/persistence/AtomicJournal.cpp',['condition','wait','sleep','syncFile','deliver(','process(','worker','writer','readinessPoll']),('shared/include/arena/persistence/AtomicJournal.h',['milliseconds','Poll','sync']),('services/lobby/include/lobby/LobbyAuthority.h',['milliseconds','Poll','Config','journal']),('services/lobby/src/LobbyAuthority.cpp',['readinessPoll','expires_after','notifyPublication','recordApplied','void admit','writing = false','deliver(jobs','resume()']),('services/lobby/src/Service.cpp',['readinessPoll','expires_after'])]:
 p=r/rel;print('\nHITS',rel,p.exists())
 if p.exists():
  for i,s in enumerate(p.read_text().splitlines()):
   if any(x in s for x in patterns):print(f'{i+1}:{s}')
for rel,a,b in [('.cache/day35-observability/collector-real-bridge-47eda/collector-real-bridge.cpp',115,270),('.cache/day35-observability/collector-real-bridge-47eda/collector-real-bridge.cpp',535,650),('shared/src/persistence/AtomicJournal.cpp',755,965),('shared/src/persistence/AtomicJournal.cpp',1000,1115)]:
 p=r/rel;print('\nFILE',rel);print('\n'.join(f'{i+1}:{s}' for i,s in enumerate(p.read_text().splitlines()) if a<=i+1<=b))
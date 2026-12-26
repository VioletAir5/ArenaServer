from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for rel,terms in [('services/lobby/src/LobbyAuthority.cpp',['struct Scheduled','struct Batch','struct Pending','scheduled.push','batch->scheduled','candidate.scheduled','struct ScheduleCell']),('services/lobby/src/RoomCoordinator.cpp',['void enqueue','actions.push','void probeNodes']),('services/room/worker/src/RoomWorker.cpp',['void finish','completion(std::','job->completion','struct Job'])]:
 p=r/rel;lines=p.read_text().splitlines();print('\nFILE',rel)
 hits=[i for i,s in enumerate(lines) if any(x in s for x in terms)]
 ranges=set()
 for i in hits:
  ranges.update(range(max(0,i-3),min(len(lines),i+12)))
 for i in sorted(ranges):print(f'{i+1}:{lines[i]}')
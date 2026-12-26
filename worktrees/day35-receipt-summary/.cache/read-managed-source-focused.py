from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for rel,terms in [('services/lobby/src/RoomCoordinator.cpp',['bool sameBase','bool sameHandoff','retry.insert','RoomPruneReceipts','manualPending']),('services/lobby/src/RoomMigration.cpp',['RoomPruneReceipts','receiptRetentionNanos','expiresAt =']),('services/lobby/src/LobbyAuthority.cpp',['canUseRoomOnly','leaseDeadlineNanos','controlFingerprint']),('services/lobby/include/lobby/ReplayArchiver.h',['milliseconds','max','Config','group']),('services/lobby/src/ReplayArchiver.cpp',['minimum','maxTicks','selectArchives','idle(','interval','nextTick'])]:
 p=r/rel;lines=p.read_text().splitlines();print('\nHITS',rel)
 for i,s in enumerate(lines):
  if any(w in s for w in terms):
   print('\n'.join(f'{j+1}:{lines[j]}' for j in range(max(0,i-2),min(len(lines),i+12))))
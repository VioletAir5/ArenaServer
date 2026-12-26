from pathlib import Path
import csv,json
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=r/'.cache/day35-managed-formal-entry';p=c/'run-smoke-20261105-234325/state/resources.csv';rows=list(csv.DictReader(p.open()));print('HEADER',list(rows[0]));print('ROWS',len(rows));print('PHASES',[(x['phase'],x['mono_ns']) for x in rows if x['phase']!='auto_cohort'])
start=43267665990987;T0=43277665990987;T1=43278665990987
for row in rows:
 dt=(int(row['mono_ns'])-T0)/1e9
 if row['phase']!='auto_cohort' or dt>=-.35:
  print('ROW',json.dumps({'T0delta_s':round(dt,6),**row}))
print('SOURCE_RELEVANT')
for rel,a,b in [('services/lobby/src/RoomCoordinator.cpp',50,100),('services/lobby/src/RoomCoordinator.cpp',1000,1058),('services/lobby/include/lobby/RoomDirectory.h',180,210),('services/lobby/src/RoomMigration.cpp',1210,1270),('.cache/day35-managed-formal-entry/managed-formal-entry.cpp',932,987)]:
 p=r/rel;print('\nFILE',rel);print('\n'.join(f'{i+1}:{s}' for i,s in enumerate(p.read_text().splitlines()) if a<=i+1<=b))
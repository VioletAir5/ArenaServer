from pathlib import Path
import json
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for p in [root/'build/compile_commands.json',root/'build/tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt']:
 print('PATH',p,p.exists())
 if p.name=='compile_commands.json' and p.exists():
  for x in json.loads(p.read_text()):
   if any(x['file'].endswith(t) for t in ['RoomCoordinator.cpp','RoomCoordinatorTest.cpp']):print(json.dumps(x,indent=2))
 elif p.exists():print(p.read_text())
for p in (root/'.cache').glob('*receipt*'): print('CACHE',p)
for p in (root/'.cache/day35-observability').glob('**/*receipt*'):print('CACHE',p)
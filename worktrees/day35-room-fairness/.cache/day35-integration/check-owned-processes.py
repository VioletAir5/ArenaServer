from pathlib import Path
import json
root='/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness'
found=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  argv=(p/'cmdline').read_bytes().split(b'\0');exe=Path(argv[0].decode()).name
  if exe in ('python3','python','ctest','gdb','g++-15','cc1plus','cmake','arena_lobby_room_coordinator_tests','arena_room_worker_tests','worker-diagnostic'):
   cwd=str((p/'cwd').resolve());joined=b' '.join(argv).decode(errors='replace')
   if root in cwd or root in joined:
    status={line.split(':',1)[0]:line.split(':',1)[1].strip() for line in (p/'status').read_text().splitlines() if ':' in line}
    found.append({'pid':int(p.name),'parent':int(status['PPid']),'state':status['State'],'command':exe,'cwd':cwd})
 except (OSError,ValueError):pass
print(json.dumps({'task_processes':found},indent=2))
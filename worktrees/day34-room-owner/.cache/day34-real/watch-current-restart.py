from pathlib import Path
import os,json,re,datetime
root=Path.cwd();out=root/'.cache/day34-real/restart-normal-20261104-121353';handle=json.loads((out/'process.json').read_text());roles={};tick=None;directory=None
wanted={str(root/'build/services/auth/ArenaAuth'):'auth',str(root/'build/services/lobby/ArenaLobby'):'lobby',str(root/'build/services/gateway/app/ArenaServer'):'gateway',str(root/'build/services/room/worker/ArenaRoom'):'room'}
for process in Path('/proc').iterdir():
 if not process.name.isdigit():continue
 try:
  executable=os.readlink(process/'exe');role=wanted.get(executable)
  if role is None:continue
  log=Path(os.readlink(process/'fd/1'));name=role
  if role=='room':name=next((r for r in ['room-a','room-b'] if r in log.name),role+'-'+process.name)
  values=dict(pid=int(process.name),rss_bytes=int((process/'statm').read_text().split()[1])*os.sysconf('SC_PAGE_SIZE'),fd=len(list((process/'fd').iterdir())))
  roles[name]=values
  if role=='lobby' and log.is_file():
   directory=log.parent
   with log.open('rb') as f:f.seek(max(0,log.stat().st_size-131072));tail=f.read().decode(errors='replace')
   ticks=[int(m.group(1)) for line in tail.splitlines() if 'room_tick' in line for m in re.finditer(r'\btick["\s:=]+(\d+)',line)]
   tick=max(ticks) if ticks else None
 except (FileNotFoundError,PermissionError,ProcessLookupError):continue
started={}
if directory:
 for role in ['auth','lobby','gateway']:
  matches=[]
  for p in directory.glob(role+'*.log'):
   if not p.is_file():continue
   with p.open('rb') as f:header=f.read(4096).decode(errors='replace')
   if '"state":"listening"' in header or 'GATEWAY_READY' in header:matches.append(p.name)
  started[role]=len(matches)
data=dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),ctest_pid=handle['pid'],live=Path('/proc/'+str(handle['pid'])).exists(),observed_last_committed_tick=tick,observed_started_generations=started,roles=roles,scope='read-only live log/process observation;not completed fault windows or final acceptance')
with (out/'observations.jsonl').open('a') as f:f.write(json.dumps(data)+'\n')
print(json.dumps(data,indent=2))
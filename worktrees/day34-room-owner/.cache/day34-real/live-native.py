from pathlib import Path
import json,os,time
root=str(Path.cwd()/'build')
rows=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  exe=os.readlink(p/'exe')
  if not exe.startswith(root):continue
  stat=(p/'stat').read_text().split();cmd=(p/'cmdline').read_bytes().split(b'\0')
  rows.append(dict(pid=int(p.name),exe=exe,command=[v.decode(errors='replace') for v in cmd if v],state=stat[2],utime_ticks=int(stat[13]),stime_ticks=int(stat[14])))
 except (OSError,ProcessLookupError):pass
print(json.dumps(rows,indent=2),flush=True)
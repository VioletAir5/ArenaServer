from pathlib import Path
import os,time,json
root=Path.cwd();prefix=str(root/'build');hz=os.sysconf('SC_CLK_TCK')
def snapshot():
 rows={}
 for p in Path('/proc').iterdir():
  if not p.name.isdigit():continue
  try:
   exe=os.readlink(p/'exe')
   if not exe.startswith(prefix):continue
   threads={}
   for t in (p/'task').iterdir():
    v=(t/'stat').read_text().split();threads[t.name]=dict(ticks=int(v[13])+int(v[14]),wchan=(t/'wchan').read_text().strip())
   rows[p.name]=dict(executable=exe,threads=threads)
  except (OSError,ProcessLookupError):pass
 return time.monotonic(),rows
first,a=snapshot();time.sleep(4);last,b=snapshot();rows=[]
for pid,p in b.items():
 if pid not in a:continue
 for tid,t in p['threads'].items():
  if tid not in a[pid]['threads']:continue
  rows.append(dict(pid=int(pid),tid=int(tid),role=Path(p['executable']).name,cpu_percent=(t['ticks']-a[pid]['threads'][tid]['ticks'])/hz/(last-first)*100,wchan=t['wchan']))
# Exact own-process CPU observations do not assert a root cause.
report=dict(seconds=last-first,threads=rows)
p=root/'.cache/day34-real'/('passive-cpu-'+str(time.time_ns())+'.json');p.write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2),flush=True)
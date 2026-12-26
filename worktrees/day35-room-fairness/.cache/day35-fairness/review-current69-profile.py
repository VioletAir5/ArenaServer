from pathlib import Path
p=Path('.cache/day35-fairness/run-current69-profile.py')
s=p.read_text()
old=" with (out/(label+'.log')).open('w') as log:p=subprocess.run(cmd,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,timeout=timeout)\n row=dict(label=label,command=cmd,exit_code=p.returncode,elapsed_seconds=time.monotonic()-t)"
new=" with (out/(label+'.log')).open('w') as log:\n  try:p=subprocess.run(cmd,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,timeout=timeout);code=p.returncode\n  except subprocess.TimeoutExpired:code=124\n row=dict(label=label,command=cmd,exit_code=code,elapsed_seconds=time.monotonic()-t)"
assert s.count(old)==1;s=s.replace(old,new).replace(" if p.returncode and label in ('normal-build','compile','link'):"," if code and label in ('normal-build','compile','link'):").replace("raise SystemExit(p.returncode)","raise SystemExit(code)").replace(" return p.returncode\n"," return code\n")
old="process=None;rc=None\n"
new="""def task_cpu(pid):
 rows={}
 for p in Path('/proc/'+str(pid)+'/task').glob('*/stat'):
  try:
   raw=p.read_text();end=raw.rfind(')');fields=raw[end+2:].split()
   rows[p.parent.name]=dict(name=raw[raw.find('(')+1:end],user_ticks=int(fields[11]),system_ticks=int(fields[12]))
  except (FileNotFoundError,ProcessLookupError):pass
 return rows
process=None;rc=None
"""
assert s.count(old)==1;s=s.replace(old,new)
s=s.replace("process.pid;save()\n","process.pid;native_started=time.monotonic();save()\n")
s=s.replace("e['perf_started_monotonic_ns']=time.monotonic_ns();save()","e['perf_started_monotonic_ns']=time.monotonic_ns();e['task_cpu_before']=task_cpu(process.pid);e['clock_ticks_per_second']=os.sysconf('SC_CLK_TCK');save()")
s=s.replace("e['perf_finished_monotonic_ns']=time.monotonic_ns()","e['perf_finished_monotonic_ns']=time.monotonic_ns();e['task_cpu_after']=task_cpu(process.pid)")
s=s.replace("elapsed=time.monotonic()-started\n  try:rc=process.wait", "elapsed=time.monotonic()-native_started\n  try:rc=process.wait")
p.write_text(s)
print('runner reviewed: native240s guard separate from build; probe timeouts recorded; per-thread CPU ticks included')

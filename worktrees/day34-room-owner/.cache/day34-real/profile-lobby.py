from pathlib import Path
import os,time,json,subprocess,signal,hashlib
root=Path.cwd();out=root/'.cache/day34-real'/('lobby-profile-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True,mode=0o700)
cmd=['ctest','--test-dir','build','-R','^LobbyProcessAcceptance$','--verbose','--output-on-failure','--output-junit',str(out/'junit.xml')]
print(json.dumps(dict(starting='diagnostic-only real process sampling',output=str(out))),flush=True)
perfversion=subprocess.run(['perf','--version'],capture_output=True,text=True)
(out/'perf-version.txt').write_text(perfversion.stdout+perfversion.stderr)
seen=set();samples=[];started=time.monotonic();deadline=started+210
log=(out/'ctest.log').open('w');child=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
try:
 while child.poll() is None and time.monotonic()<deadline:
  for p in Path('/proc').iterdir():
   if not p.name.isdigit():continue
   try:
    if os.readlink(p/'exe')!=str(root/'build/services/lobby/ArenaLobby'):continue
    key=(p.name,int((time.monotonic()-started)//8))
    if key in seen or any(s['pid']==int(p.name) and s['process'].poll() is None for s in samples):continue
    seen.add(key)
    data=out/(p.name+'-'+str(key[1])+'.data');f=(out/(data.stem+'.perf.log')).open('w')
    proc=subprocess.Popen(['perf','record','-e','cpu-clock:u','-F','97','-g','--call-graph','fp','-p',p.name,'-o',str(data),'--','sleep','6'],stdout=f,stderr=subprocess.STDOUT)
    samples.append(dict(pid=int(p.name),process=proc,log=f,data=data))
   except (OSError,ProcessLookupError):pass
  time.sleep(.1)
 if child.poll() is None:
  os.killpg(child.pid,signal.SIGTERM)
  try:child.wait(timeout=15)
  except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
finally:
 log.close()
 for item in samples:
  if item['process'].poll() is None:item['process'].send_signal(signal.SIGINT)
  try:item['process'].wait(timeout=10)
  except subprocess.TimeoutExpired:item['process'].kill();item['process'].wait()
  item['log'].close()
rows=[]
for s in samples:
 row=dict(pid=s['pid'],data=str(s['data'].relative_to(root)),perf_exit=s['process'].returncode)
 if s['data'].exists() and s['data'].stat().st_size:
  for name,args in [('flat',['--no-children']),('children',['--children'])]:
   output=s['data'].with_suffix('.'+name+'.txt')
   with output.open('w') as f:r=subprocess.run(['perf','report','--stdio','--no-demangle','--percent-limit','1','-i',str(s['data']),*args],stdout=f,stderr=subprocess.STDOUT,timeout=20)
   row[name+'_exit']=r.returncode
 rows.append(row)
report=dict(diagnostic_only=True,formal_acceptance=False,test_exit=child.returncode,seconds=time.monotonic()-started,profiles=rows)
(out/'evidence.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2),flush=True)
from pathlib import Path
import subprocess,os,time,signal,json,hashlib
root=Path.cwd();out=root/'.cache/day35-fairness/release4dea-unscored-steady-profile-20261104-223944';path=out/'perf.data';file=out/'derived-profile-audit.json'
a=json.loads(file.read_text());assert len(a['commands'])==1 and a['commands'][0]['label']=='perf-report-leaf' and a['commands'][0]['exit_code']==-11
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();assert sha(path)==a['record_sha256_before']
args=['/usr/local/bin/perf','script','--ns','--show-lost-events','-F','+period','-i',str(path)];begin=time.monotonic()
with (out/'perf-script.derived.log').open('w') as log:
 p=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 print(json.dumps(dict(stage='single authorized normal perf script read',pid=p.pid,directory=str(out))),flush=True)
 try:code=p.wait(timeout=60)
 except subprocess.TimeoutExpired:
  os.killpg(p.pid,signal.SIGTERM)
  try:p.wait(timeout=3)
  except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
  code=124
row=dict(label='perf-script',command=args,exit_code=code,elapsed_seconds=time.monotonic()-begin,pid_gone=not Path('/proc/'+str(p.pid)).exists());a['commands'].append(row);a['record_sha256_after']=sha(path);assert a['record_sha256_after']==a['record_sha256_before']
a['read_tools_succeeded']=all(c['exit_code']==0 for c in a['commands']);a['classification']='Original controlled SIGINT finalized record; report reader crashed(-11). Do not call full profile verified or SLO green.'
file.write_text(json.dumps(a,indent=2)+'\n');print(json.dumps(row),flush=True);print(json.dumps(a['data_section']))
raise SystemExit(0 if code==0 else 1)
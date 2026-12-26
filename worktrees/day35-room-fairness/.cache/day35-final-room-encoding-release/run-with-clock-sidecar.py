#!/usr/bin/env python3
"""Draft optional wrapper: unchanged supervisor plus independent read-only sidecar."""
from pathlib import Path
import argparse,subprocess,json,hashlib,sys,datetime
C=Path(__file__).resolve().parent
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=argparse.ArgumentParser();a.add_argument('--commit',required=True);a.add_argument('--build-dir',type=Path,required=True);args=a.parse_args()
plan=json.loads((C/'plan.json').read_text());build=args.build_dir.resolve();e=json.loads((build/'evidence.json').read_text())
assert args.commit==plan['target_commit']==e['source_commit']
assert e['plan_sha']==sha(C/'plan.json')
assert e['status']=='BUILT_NOT_RUN' and e['fresh_TU_count']==1 and e['actual_migration_archive_link_occurrences']==1 and e['source_stable'] and not e['diagnostic_only']
for p,v in plan['prepared_files'].items():assert sha(C/p)==v,p
assert sha(C/'clock-sidecar.py')=='43aaf10e8f10e3864d5e6fc35c7768dc9f8d6ec36f70dcaabcd8029ae76ddc80'
run=C/('sidecar-launch-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));run.mkdir()
record={'source_commit':args.commit,'build':str(build),'extra_clock_instrumentation':True,'instrumentation_overhead_unmeasured':True,'formal_slo':False,'sidecar_source_sha':sha(C/'clock-sidecar.py'),'wrapper_source_sha':sha(C/'run-with-clock-sidecar.py')}
def save():(run/'evidence.json').write_text(json.dumps(record,indent=2)+'\n')
argv=[sys.executable,str(C/'supervise-smoke.py'),'--commit',args.commit,'--mode','release','--profile','smoke','--build-dir',str(build)]
clock=None;clocklog=None
with (run/'supervisor-output.log').open('w') as log:
 proc=subprocess.Popen(argv,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1)
 record.update(supervisor_pid=proc.pid,argv=argv);save()
 for line in proc.stdout:
  log.write(line);log.flush();print(line,end='',flush=True)
  try:message=json.loads(line)
  except ValueError:continue
  if message.get('status')=='RUNNING':
   assert clock is None
   pid=message['pid'];assert pid==message['tgid']
   stat=Path('/proc',str(pid),'stat').read_text();starttoken=int(stat[stat.rindex(')')+2:].split()[19])
   sideargv=[sys.executable,str(C/'clock-sidecar.py'),'--pid',str(pid),'--starttoken',str(starttoken),'--out',str(run/'timex.csv'),'--max-seconds','45','--interval','0.5']
   clocklog=(run/'sidecar-output.log').open('w');clock=subprocess.Popen(sideargv,stdout=clocklog,stderr=subprocess.STDOUT)
   record.update(native_pid=pid,native_starttoken=starttoken,sidecar_pid=clock.pid,sidecar_argv=sideargv);save()
 record['supervisor_rc']=proc.wait()
if clock:
 try:record['sidecar_rc']=clock.wait(timeout=50)
 except subprocess.TimeoutExpired:record['sidecar_wait_timeout']=True
 finally:clocklog.close()
 record['sidecar_pid_gone']=not Path('/proc',str(clock.pid)).exists()
record['supervisor_pid_gone']=not Path('/proc',str(proc.pid)).exists();save()
print(json.dumps({'wrapper_evidence':str(run/'evidence.json'),'supervisor_rc':record['supervisor_rc'],'sidecar_rc':record.get('sidecar_rc'),'sidecar_wait_timeout':record.get('sidecar_wait_timeout',False)}),flush=True)
raise SystemExit(record['supervisor_rc'] or record.get('sidecar_rc',1))

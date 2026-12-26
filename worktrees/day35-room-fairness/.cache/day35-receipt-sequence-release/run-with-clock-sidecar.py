from pathlib import Path
import subprocess,json,hashlib,sys,datetime
C=Path(__file__).resolve().parent
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert sha(C/'clock-sidecar.py')=='43aaf10e8f10e3864d5e6fc35c7768dc9f8d6ec36f70dcaabcd8029ae76ddc80'
commit='c81f93555a7029af32435904545cbd87a660fe5f'
build=C/'build-release-20261106-151539';e=json.loads((build/'evidence.json').read_text());assert e['status']=='BUILT_NOT_RUN' and e['fresh_TU_count']==1 and e['actual_migration_archive_link_occurrences']==1 and e['source_stable']
run=C/('sidecar-launch-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));run.mkdir()
record={'source_commit':commit,'extra_clock_instrumentation':True,'instrumentation_overhead_unmeasured':True,'formal_slo':False,'sidecar_source_sha':sha(C/'clock-sidecar.py')}
args=[sys.executable,str(C/'supervise-smoke.py'),'--commit',commit,'--mode','release','--profile','smoke','--build-dir',str(build)]
clock=None
with (run/'supervisor-output.log').open('w') as log:
 proc=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1)
 record.update(supervisor_pid=proc.pid,argv=args)
 for line in proc.stdout:
  log.write(line);log.flush();print(line,end='',flush=True)
  try:d=json.loads(line)
  except ValueError:continue
  if d.get('status')=='RUNNING':
   assert clock is None
   pid=d['pid'];assert pid==d['tgid'];stat=Path('/proc',str(pid),'stat').read_text();starttoken=int(stat[stat.rindex(')')+2:].split()[19])
   argv=[sys.executable,str(C/'clock-sidecar.py'),'--pid',str(pid),'--starttoken',str(starttoken),'--out',str(run/'timex.csv'),'--max-seconds','45','--interval','0.5']
   clocklog=(run/'sidecar-output.log').open('w');clock=subprocess.Popen(argv,stdout=clocklog,stderr=subprocess.STDOUT);record.update(native_pid=pid,native_starttoken=starttoken,sidecar_pid=clock.pid,sidecar_argv=argv);(run/'evidence.json').write_text(json.dumps(record,indent=2)+'\n')
 record['supervisor_rc']=proc.wait()
if clock:
 record['sidecar_rc']=clock.wait(timeout=50);clocklog.close();record['sidecar_pid_gone']=not Path('/proc',str(clock.pid)).exists()
record['supervisor_pid_gone']=not Path('/proc',str(proc.pid)).exists();(run/'evidence.json').write_text(json.dumps(record,indent=2)+'\n');print(json.dumps({'wrapper_evidence':str(run/'evidence.json'),'supervisor_rc':record['supervisor_rc'],'sidecar_rc':record.get('sidecar_rc')}),flush=True)
raise SystemExit(record['supervisor_rc'] or record.get('sidecar_rc',1))

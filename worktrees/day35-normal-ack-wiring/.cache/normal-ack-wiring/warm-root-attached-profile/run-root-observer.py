from pathlib import Path
import json,os,subprocess,time,hashlib,signal,traceback
R=Path(__file__).parent
P=json.loads((R/'plan.json').read_text())
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def stat(pid):
 s=Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split();return {'state':s[0],'ppid':int(s[1]),'pgid':int(s[2]),'sid':int(s[3]),'birth':s[19]}
def gone(pid):
 try:os.killpg(pid,0);return False
 except ProcessLookupError:return True
def snapshot():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
def check():
 assert sha(P['binary'])==P['binary_sha256']
 for f,h in P['source_pins'].items():assert sha(f)==h
assert os.getuid()==0
assert sha(P['perf'])==P['perf_sha256'];check()
E={'scope':P['scope'],'resources_before':snapshot(),'commands':[],'status':'waiting_for_owned_target'}
def save():
 q=R/'root-evidence.json';q.write_text(json.dumps(E,indent=2)+'\n');os.chown(q,P['uid'],P['gid'])
save();print('OWNED_PID_OBSERVER_READY',flush=True)
end=time.monotonic()+90
while not (R/'target.json').exists() and time.monotonic()<end:time.sleep(.01)
assert (R/'target.json').exists()
target=json.loads((R/'target.json').read_text());pid=target['pid'];before=stat(pid);assert before==target['identity'] and before['ppid']==target['parent'] and before['pgid']==before['sid']==pid
assert Path('/proc',str(pid),'status').read_text().split('Uid:',1)[1].split()[0]==str(P['uid'])
assert os.readlink('/proc/'+str(pid)+'/exe')==P['binary'] and Path('/proc',str(pid),'cmdline').read_bytes().split(b'\0')[:-1]==[x.encode() for x in P['argv']]
E.update(target=target,status='recording')
def run(name,argv,timeout):
 row={'name':name,'argv':argv};E['commands'].append(row);save()
 log=R/(name+'.log')
 with log.open('wb') as out:
  p=subprocess.Popen(argv,cwd=R,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
  row.update(pid=p.pid,identity=stat(p.pid));save()
  try:row['rc']=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   p.send_signal(signal.SIGINT);row['observer_timeout']=True;row['rc']=p.wait(timeout=5)
 row.update(reaped=p.poll() is not None,group_gone=gone(p.pid),log_sha256=sha(log));os.chown(log,P['uid'],P['gid']);save();assert row['group_gone'];return row
try:
 record=run('perf-record',[P['perf'],'record','--no-buildid-cache','--clockid','mono','-e','cpu-clock:u','-F','99','--call-graph','dwarf,8192','-m','64','--max-size=256M','-o',str(R/'perf.data'),'-p',str(pid)],120)
 assert record['rc']==0 and (R/'perf.data').stat().st_size>0
 for name,args in [('perf-script',['script','-i',str(R/'perf.data'),'--ns','-F','pid,tid,time,event,ip,sym,dso']),('perf-report',['report','-i',str(R/'perf.data'),'--stdio','--children','-g','none','--sort','symbol','--percent-limit','0.5'])]:assert run(name,[P['perf'],*args],120)['rc']==0
 E.update(status='profile_terminal_unscored',perf_data_sha256=sha(R/'perf.data'),perf_data_bytes=(R/'perf.data').stat().st_size)
except BaseException as exc:E.update(status='observer_failed',error=repr(exc),traceback=traceback.format_exc())
finally:
 for name in ['perf.data','perf.data.old']:
  q=R/name
  if q.exists():
   info=q.lstat();assert q.is_file() and not q.is_symlink() and info.st_nlink==1;os.chown(q,P['uid'],P['gid'])
 E['resources_after']=snapshot();check();save();print(json.dumps({'evidence':str(R/'root-evidence.json'),'state':E['status'],'commands':[(x['name'],x.get('rc')) for x in E['commands']]}),flush=True)

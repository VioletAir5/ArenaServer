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
E={'scope':P['scope'],'resources_before':snapshot(),'commands':[],'status':'running'}
def save(): (R/'user-evidence.json').write_text(json.dumps(E,indent=2)+'\n')
check();assert os.getuid()==P['uid']!=0;save()
with (R/'native.log').open('wb') as out:
 p=subprocess.Popen(P['argv'],cwd=R,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=dict(os.environ,UBSAN_OPTIONS='halt_on_error=1:print_stacktrace=1'))
 identity=stat(p.pid);E.update(pid=p.pid,identity=identity);(R/'target.json').write_text(json.dumps({'pid':p.pid,'identity':identity,'parent':os.getpid(),'argv':P['argv'],'uid':os.getuid()},indent=2)+'\n');save();print('OWNED_TEST_PID '+str(p.pid)+' birth '+identity['birth'],flush=True)
 try:E['rc']=p.wait(timeout=120)
 except subprocess.TimeoutExpired:
  E['timeout']=True;p.send_signal(signal.SIGTERM)
  try:p.wait(timeout=5)
  except subprocess.TimeoutExpired:p.kill();p.wait(timeout=5)
E.update(reaped=p.poll() is not None,group_gone=gone(p.pid),resources_after=snapshot(),status='diagnostic_terminal',native_log_sha256=sha(R/'native.log'));check();save();print(json.dumps({'evidence':str(R/'user-evidence.json'),'rc':E.get('rc'),'group_gone':E['group_gone']}),flush=True)

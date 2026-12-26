from pathlib import Path
import subprocess,json,os,hashlib,time,traceback
D=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-first-real-public-profile')
a=json.loads((D/'active-materialization.json').read_text());R=Path(a['run']);sp=Path(a['spec']);root=Path(a['root'])
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
E=json.loads((R/'evidence.json').read_text());assert E['status']=='materialized_not_started' and sha(sp)==E['spec_sha256'] and not root.exists()
spec=json.loads(sp.read_text());M=Path(spec['fixture']['repository'])
def save():(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def birth(pid):
 try:return Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()[19]
 except FileNotFoundError:return None
E.update(status='running',actual_run=True,root_owner_pid=os.getpid(),resources_before={'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))});save()
argv=[spec['fixture']['python'],'-B',str(M/'tests/lobby/PublicFairnessController.py'),'--spec',str(sp)]
E['argv']=argv
env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',PYTHONUNBUFFERED='1')
for k in ['LD_PRELOAD','LD_AUDIT']:env.pop(k,None)
fd=os.open(R/'controller.log',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
with os.fdopen(fd,'wb') as out:
 p=subprocess.Popen(argv,cwd=M,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=env)
 E.update(controller_pid=p.pid,controller_birth=birth(p.pid),started_ns=time.monotonic_ns());save()
 while p.poll() is None:
  E['elapsed_seconds']=(time.monotonic_ns()-E['started_ns'])/1e9
  if E['elapsed_seconds']>420:E['guard_overrun_waiting_owned_cleanup']=True
  save();time.sleep(.5)
 E.update(rc=p.wait(),controller_reaped=True,controller_birth_remaining=birth(p.pid),elapsed_seconds=(time.monotonic_ns()-E['started_ns'])/1e9)
E['controller_log_sha256']=sha(R/'controller.log')
result=root/'public-fairness-result.json'
if result.is_file():E['public_result']=json.loads(result.read_text());E['public_result_sha256']=sha(result)
E['resources_after']={'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
E['status']='controller_exited_requires_evidence_audit';save()
print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'rc':E['rc'],'elapsed':E['elapsed_seconds'],'result_exists':result.exists()}),flush=True)

import hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback,xml.etree.ElementTree as ET
from pathlib import Path
S=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-rpc-reuse')
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
Binding=S/'.cache/day35-rpc-sequential-reuse/worker-followup-binding.json'
FILES=json.loads(Binding.read_text())['source_pins']
R=S/'.cache/day35-rpc-sequential-reuse'/('worker-followup-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()))
R.mkdir(); E={'scope':'focused existing Debug UBSan; changed Worker34 plus unrun AuthService7; prior118 unchanged tests qualified separately; no six-process/public workload, not full fresh-header closure or Day35 acceptance','source_pins':FILES,'commands':[],'status':'running','pg':False,'fault_injection':False,'full_day35':False}
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(): (R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def birth(pid):
 try:return Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()[19]
 except FileNotFoundError:return None
def snapshot():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
def checkpins(root):
 for f,h in FILES.items():assert sha(root/f)==h,(root,f)
def groupgone(pgid):
 try:os.killpg(pgid,0);return False
 except ProcessLookupError:return True
def cleanup(p,row):
 row['cleanup_required']=True
 if not groupgone(p.pid):
  os.killpg(p.pid,signal.SIGTERM)
  until=time.monotonic()+5
  while time.monotonic()<until:
   p.poll()
   if groupgone(p.pid):break
   time.sleep(.02)
  if not groupgone(p.pid):
   os.killpg(p.pid,signal.SIGKILL)
 if p.poll() is None:p.wait(timeout=5)
 row['cleanup_group_gone']=groupgone(p.pid);save()
def run(name,argv,cwd,timeout):
 log=R/(name+'.log');row={'name':name,'argv':list(map(str,argv)),'cwd':str(cwd)};E['commands'].append(row);save()
 with log.open('wb') as out:
  p=subprocess.Popen(list(map(str,argv)),cwd=cwd,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=dict(os.environ,UBSAN_OPTIONS="halt_on_error=1:print_stacktrace=1"))
  row.update(pid=p.pid,birth=birth(p.pid),pgid=p.pid);save()
  try:row['rc']=p.wait(timeout=timeout)
  except BaseException:
   cleanup(p,row);raise
 row['reaped']=p.poll() is not None;row['pid_birth_remaining']=birth(p.pid)
 row['group_gone']=groupgone(p.pid)
 if not row['group_gone']:cleanup(p,row)
 row['log_sha256']=sha(log);save();assert 'runtime error:' not in log.read_text(errors='replace');assert row['rc']==0,(name,row['rc'],str(log));assert row['group_gone']
 return log
E['resources_before']=snapshot();save()
try:
 binding=json.loads(Binding.read_text());E['binding_sha256']=sha(Binding)
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=M,text=True).strip()==binding['base']
 checkpins(S);checkpins(M)
 for f,h in binding['support_pins'].items():assert sha(S/f)==h and sha(M/f)==h
 changed=subprocess.check_output(['git','status','--porcelain'],cwd=M,text=True).splitlines()
 assert {x[3:] for x in changed}==set(FILES),changed
 targets=[x[0] for x in binding['runset']]+binding['production_targets']
 log=run('build',['/usr/local/bin/cmake','--build',B,'--target',*targets,'--parallel','2','--verbose'],M,1200)
 E['actual_compile_commands']=[x for x in log.read_text().splitlines() if ' -c ' in x and 'g++' in x]
 paths=[B/d/a for a,d,f in binding['runset']]+[B/'services/gateway/app/ArenaServer',B/'services/auth/ArenaAuth',B/'services/lobby/ArenaLobby',B/'services/room/worker/ArenaRoom']
 E['binaries']={str(p):sha(p) for p in paths};save()
 E['tests_passed']=0;E['case_names']={}
 for target,directory,source in binding['runset']:
  xmlpath=R/(target+'.xml');run(target,[B/directory/target,'--gtest_output=xml:'+str(xmlpath)],M,120)
  xml=ET.parse(xmlpath).getroot();cases=xml.findall('.//testcase')
  expected=set(re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)',(M/directory/source).read_text()))
  assert {(x.get('classname'),x.get('name')) for x in cases}==expected
  assert len(cases)==binding['expected_tests'][target]
  assert not xml.findall('.//failure') and not xml.findall('.//skipped') and int(xml.get('disabled','0'))==0
  E['tests_passed']+=len(cases);E['case_names'][target]=[x.get('name') for x in cases];save()
 assert E['tests_passed']==binding['expected_total']
 E['binaries_after']={p:sha(p) for p in E['binaries']};assert E['binaries_after']==E['binaries']
 for c in E['commands']:assert 'runtime error:' not in (R/(c['name']+'.log')).read_text()
 checkpins(S);checkpins(M)
 for f,h in binding['support_pins'].items():assert sha(S/f)==h and sha(M/f)==h
 E['resources_after']=snapshot();assert E['resources_before']==E['resources_after']
 E['status']='passed';save();print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'passed':E['tests_passed'],'actual_fresh_tus':len(E['actual_compile_commands'])}),flush=True)
except BaseException as exc:
 E['status']='failed';E['error']=repr(exc);E['traceback']=traceback.format_exc();E['resources_after']=snapshot();save();print(json.dumps({'evidence':str(R/'evidence.json'),'error':repr(exc)}),flush=True);raise

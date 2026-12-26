from pathlib import Path
import subprocess,json,hashlib,time,os,signal,traceback,re,xml.etree.ElementTree as ET
H=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-hot-operations')
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
D=H/'.cache/day35-hot-operations'
binding=json.loads((D/'normal-binding.json').read_text())
hot=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-hot-service-wiring/.cache/day35-hot-service-wiring/normal-binding.json')
hotpins=json.loads(hot.read_text())['source_pins']
R=D/('normal-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()));R.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def snap():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
E={'status':'running','scope':binding['scope'],'binding_sha256':sha(D/'normal-binding.json'),'source_pins':binding['source_pins'],'hot5_pins':hotpins,'resources_before':snap(),'commands':[],'PG':False,'fault_service':False,'fullDay35':False}
def save():(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def check():
 for f,h in binding['source_pins'].items():assert sha(H/f)==h and sha(M/f)==h,(f,'ops')
 for f,h in hotpins.items():assert sha(M/f)==h,(f,'HOT5')
 for f,h in binding['mirror_extra_pins'].items():assert sha(M/f)==h,(f,'Root')
def groupgone(pid):
 try:os.killpg(pid,0);return False
 except ProcessLookupError:return True
def run(name,argv,timeout):
 row={'name':name,'argv':list(map(str,argv))};E['commands'].append(row);save()
 with (R/(name+'.log')).open('wb') as out:
  p=subprocess.Popen(row['argv'],cwd=M,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=dict(os.environ,UBSAN_OPTIONS='halt_on_error=1:print_stacktrace=1',PYTHONDONTWRITEBYTECODE='1'))
  row.update(pid=p.pid,birth=Path('/proc',str(p.pid),'stat').read_text().split(') ',1)[1].split()[19]);save()
  try:row['rc']=p.wait(timeout=timeout)
  except BaseException:
   if not groupgone(p.pid):os.killpg(p.pid,signal.SIGTERM)
   p.wait(timeout=5);raise
 row.update(reaped=True,group_gone=groupgone(p.pid),log_sha256=sha(R/(name+'.log')));save()
 log=(R/(name+'.log')).read_text(errors='replace')
 assert row['rc']==0 and row['group_gone'],(name,row['rc'],str(R/(name+'.log')),log[-5000:])
 assert 'runtime error:' not in log
 return log
save()
try:
 check()
 run('configure',['/usr/local/bin/cmake','-S',M,'-B',B],90)
 run('build',['/usr/local/bin/cmake','--build',B,'--parallel','2','--target','arena_hot_offer_operations_tests','arena_normal_ack_operations_tests','arena_normal_ack_operations_server_tests','ArenaLobby'],480)
 E['binaries']={};E['tests']={}
 for name,target,source,count in [('hot','arena_hot_offer_operations_tests','HotOfferOperationsTest.cpp',15),('normal','arena_normal_ack_operations_tests','NormalAckOperationsTest.cpp',23),('server','arena_normal_ack_operations_server_tests','NormalAckOperationsServerTest.cpp',13)]:
  elf=B/'tests/lobby'/target;before=sha(elf);E['binaries'][target]=before
  run(name,[elf,'--gtest_output=xml:'+str(R/(name+'.xml'))],120)
  x=ET.parse(R/(name+'.xml')).getroot();cases=x.findall('.//testcase')
  expected=set(re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)',(M/'tests/lobby'/source).read_text()))
  assert {(a.get('classname'),a.get('name')) for a in cases}==expected and len(cases)==count
  assert not x.findall('.//failure') and not x.findall('.//skipped') and int(x.get('disabled','0'))==0
  assert before==sha(elf);E['tests'][name]=count;save()
 E['ArenaLobby_sha256']=sha(B/'services/lobby/ArenaLobby')
 check();E['resources_after']=snap();assert E['resources_after']==E['resources_before']
 E['status']='passed';E['tests_passed']=sum(E['tests'].values());save();print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'passed':E['tests_passed']}),flush=True)
except BaseException as exc:
 E.update(status='failed',error=repr(exc),traceback=traceback.format_exc(),resources_after=snap());save();raise

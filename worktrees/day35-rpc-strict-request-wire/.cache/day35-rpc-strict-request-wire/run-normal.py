from pathlib import Path
import subprocess,json,hashlib,time,os,signal,traceback,re,xml.etree.ElementTree as ET
S=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-rpc-strict-request-wire');D=S/'.cache/day35-rpc-strict-request-wire'
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
R=D/('normal-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()));R.mkdir()
bind=json.loads((D/'normal-binding.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def snap():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
E={'status':'running','scope':'FocusedDebugUBSan defaultcompat+strict rawshape59Core/28realprivateendpoint planned; actualCMakeMDreachableconsumerrebuild, notwholealltargets/headerclosure or2MiB/SLO. Stagecandidate9e76presentrelatednotclaimedtested.','binding':bind,'commands':[],'resources_before':snap(),'PG':False,'RoomSIGKILL':False}
def save():(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def check():
 for f,h in bind['pins'].items():assert sha(S/f)==h and sha(M/f)==h
 for key in ['private_enable','related_pins']:
  for f,h in bind[key].items():assert sha(M/f)==h
def gone(pid):
 try:os.killpg(pid,0);return False
 except ProcessLookupError:return True
def run(name,argv,timeout):
 row={'name':name,'argv':list(map(str,argv))};E['commands'].append(row);save()
 with (R/(name+'.log')).open('wb') as out:
  p=subprocess.Popen(row['argv'],cwd=M,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=dict(os.environ,UBSAN_OPTIONS='halt_on_error=1:print_stacktrace=1',PYTHONDONTWRITEBYTECODE='1'))
  row.update(pid=p.pid,birth=Path('/proc',str(p.pid),'stat').read_text().split(') ',1)[1].split()[19]);save()
  try:row['rc']=p.wait(timeout=timeout)
  except BaseException:
   if not gone(p.pid):os.killpg(p.pid,signal.SIGTERM)
   p.wait(timeout=5);raise
 row.update(reaped=True,group_gone=gone(p.pid),log_sha256=sha(R/(name+'.log')));save()
 log=(R/(name+'.log')).read_text(errors='replace')
 assert row['rc']==0 and row['group_gone'],(name,row['rc'],str(R/(name+'.log')),log[-8000:])
 assert 'runtime error:' not in log
 return log
save()
try:
 check()
 targets=['arena_rpc_client_tests','arena_rpc_server_tests','arena_rpc_trace_tests','arena_normal_ack_operations_server_tests','arena_hot_offer_operations_tests','ArenaLobby']
 run('configure',['/usr/local/bin/cmake','-S',M,'-B',B],90)
 run('build',['/usr/local/bin/cmake','--build',B,'--parallel','2','--target',*targets],600)
 E['tests']={};E['binaries']={}
 entries=[('client','arena_rpc_client_tests','tests/shared/rpc/RpcClientTest.cpp'),('server','arena_rpc_server_tests','tests/shared/rpc/RpcServerTest.cpp'),('trace','arena_rpc_trace_tests','tests/shared/rpc/RpcTraceTest.cpp'),('private','arena_normal_ack_operations_server_tests','tests/lobby/NormalAckOperationsServerTest.cpp'),('hotops','arena_hot_offer_operations_tests','tests/lobby/HotOfferOperationsTest.cpp')]
 for name,target,source in entries:
  elf=(B/'tests/shared/rpc' if name in ['client','server','trace'] else B/'tests/lobby')/target
  h=sha(elf);E['binaries'][target]=h
  run(name,[elf,'--gtest_output=xml:'+str(R/(name+'.xml'))],150)
  x=ET.parse(R/(name+'.xml')).getroot();cases=x.findall('.//testcase')
  expected=set(re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)',(M/source).read_text()))
  assert {(c.get('classname'),c.get('name')) for c in cases}==expected and len(cases)==len(expected)
  assert not x.findall('.//failure') and not x.findall('.//skipped') and int(x.get('disabled','0'))==0 and sha(elf)==h
  E['tests'][name]=len(cases);save()
 check();E['ArenaLobby_sha256']=sha(B/'services/lobby/ArenaLobby')
 E['resources_after']=snap();assert E['resources_after']==E['resources_before']
 E['status']='passed';E['tests_passed']=sum(E['tests'].values());save();print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'passed':E['tests_passed'],'counts':E['tests']}),flush=True)
except BaseException as exc:
 E.update(status='failed',error=repr(exc),traceback=traceback.format_exc(),resources_after=snap());save();raise

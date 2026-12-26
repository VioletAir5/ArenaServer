from pathlib import Path
import asyncio,ctypes,json,os,socket,struct,subprocess,sys,time,threading
sys.dont_write_bytecode=True
root=Path.cwd();sys.path.insert(0,str(root/'tests/runtime'))
import ConfigDiscoveryIntegrationTest as m
original=m.Acceptance.publish
# Permit read-only sibling inspection of this one short-lived diagnostic child.
original_popen=subprocess.Popen
prctl=ctypes.CDLL(None,use_errno=True).prctl
def diagnostic_popen(command,*args,**kwargs):
 if isinstance(command,(list,tuple)) and Path(command[0]).name=='ArenaLobby':
  if kwargs.get('preexec_fn') is not None:raise RuntimeError('unexpected child setup')
  def permit_private_inspection():
   if prctl(0x59616d61,ctypes.c_ulong(-1).value,0,0,0)!=0:os._exit(126)
  kwargs['preexec_fn']=permit_private_inspection
 return original_popen(command,*args,**kwargs)
subprocess.Popen=diagnostic_popen
async def direct(test,port,service,token):
 from shared.runtime.rpc import Client,RpcError
 client=Client(test.protocol,'127.0.0.1',port,service_token=token,caller_service='lobby',target_service=service)
 try:
  reply=await client.call('health.ready',timeout=.3,correlation_id='readiness-diagnostic')
  result=dict(status='OK',payload_bytes=len(reply))
  if service=='room':
   msg=test.protocol.message('arena.room.HealthReply')();msg.ParseFromString(reply)
   result.update(ready=msg.ready,worker_id=msg.worker_id,node_id=msg.node_id)
  return result
 except RpcError as e:return dict(status=int(e.status))
 except Exception as e:return dict(error_type=type(e).__name__)
def raw_civil_ms():
 class Timespec(ctypes.Structure):
  _fields_=[('tv_sec',ctypes.c_long),('tv_nsec',ctypes.c_long)]
 value=Timespec();libc=ctypes.CDLL(None,use_errno=True)
 if libc.syscall(228,0,ctypes.byref(value))!=0:raise OSError(ctypes.get_errno())
 return value.tv_sec*1000+value.tv_nsec/1e6

clock_samples=[]
clock_stop=threading.Event()
def sample_clocks():
 while not clock_stop.wait(.02):
  before=time.time()*1000;kernel=raw_civil_ms();after=time.time()*1000
  clock_samples.append(dict(monotonic=time.monotonic(),parent_ms=(before+after)/2,kernel_ms=kernel,
   ahead_ms=kernel-(before+after)/2,uncertainty_ms=after-before))
  if len(clock_samples)>5000:del clock_samples[:1000]
threading.Thread(target=sample_clocks,daemon=True).start()
def native_health(test,node):
 started=time.monotonic();civil=time.time()*1000;deadline=int(civil+300)
 request=test.protocol.Request(request_id=1,correlation_id='wire-clock-diagnostic',method='health.ready',
  deadline_unix_ms=deadline,service_token=test.room_token,protocol_version=1,
  caller_service='lobby',target_service='room',service_path=['lobby'])
 payload=request.SerializeToString()
 def exact(peer,count):
  data=b''
  while len(data)<count:
   block=peer.recv(count-len(data))
   if not block:raise EOFError()
   data+=block
  return data
 row=dict(parent_civil_ms=civil,request_deadline_ms=deadline,request_budget_ms=300)
 try:
  with socket.create_connection(('127.0.0.1',test.ports[node]),timeout=1) as peer:
   row['kernel_civil_before_send_ms']=raw_civil_ms()
   peer.sendall(struct.pack('!I',len(payload))+payload)
   size=struct.unpack('!I',exact(peer,4))[0]
   if size>32768:raise ValueError('reply bound')
   response=test.protocol.Response.FromString(exact(peer,size))
   row.update(network_response_received=True,status=int(response.status),reply_protocol=response.protocol_version,
    kernel_civil_after_response_ms=raw_civil_ms(),parent_after_response_ms=time.time()*1000,
    elapsed_ms=(time.monotonic()-started)*1000)
 except Exception as e:row.update(network_response_received=False,error_type=type(e).__name__,elapsed_ms=(time.monotonic()-started)*1000)
 return row

def capture(test):
 out=test.args.report.parent;out.mkdir(exist_ok=True,parents=True)
 try:
  cmd=['gdb','-q','-nx','-batch','-p',str(test.children['lobby'].process.pid),'-ex','set pagination off',
   '-ex','source '+str(root/'.cache/day34-real/restart-renewal/discovery-gdb.py'),'-ex','detach']
  process=subprocess.run(cmd,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=15)
  (out/'gdb-lobby.log').write_text(process.stdout)
 except Exception as error:(out/'gdb-lobby.log').write_text(type(error).__name__)
 fixture_before=time.time()*1000
 env={key:value for key,value in os.environ.items() if key!='LD_PRELOAD' and not key.startswith('ARENA_TEST_CLOCK_')}
 child_ms=float(subprocess.check_output([sys.executable,'-c','import time;print(time.time()*1000)'],env=env,text=True))
 fixture_after=time.time()*1000
 failure=dict(current_case=test.report.get('current_case'),original_publish_timeout=3,
  parent_fixture_civil_before_ms=fixture_before,parent_fixture_civil_after_ms=fixture_after,
  raw_unpreloaded_subprocess_civil_ms=child_ms,kernel_civil_ms=raw_civil_ms(),
  minimum_unpreloaded_ahead_ms=child_ms-fixture_after,maximum_unpreloaded_ahead_ms=child_ms-fixture_before,
  room_wire_probes={node:native_health(test,node) for node in test.room_roles},
  clock_samples=clock_samples.copy())
 for role in ('auth','lobby','gateway',*test.room_roles):
  try:
   failure.setdefault('http',{})[role]=m.health_http(test.ports[role+'-health'])
   pid=test.children[role].process.pid
   environment=dict(value.split('=',1) for value in Path('/proc/'+str(pid)+'/environ').read_text().split('\x00') if '=' in value)
   keys=('LD_PRELOAD','ARENA_TEST_CLOCK_REALTIME_NS','ARENA_TEST_CLOCK_MONOTONIC_NS')
   failure.setdefault('role_clock_environment',{})[role]={key:environment.get(key) for key in keys}
  except Exception as e:failure.setdefault('http',{})[role]=dict(error_type=type(e).__name__)
 (out/'live-clock.json').write_text(json.dumps(failure,indent=2)+'\n')
original_run=m.Acceptance.run
def wrapped_run(test):
 try:
  return original_run(test)
 except BaseException:
  capture(test)
  raise
m.Acceptance.run=wrapped_run
raise SystemExit(m.main())

from pathlib import Path
p=Path('.cache/day34-real/restart-renewal/discovery-live.py');s=p.read_text().replace('import asyncio,json,subprocess,sys,time','import asyncio,ctypes,json,os,socket,struct,subprocess,sys,time')
a=s.index('def capture(test):');b=s.index('original_run=m.Acceptance.run')
s=s[:a]+'''def raw_civil_ms():
 class Timespec(ctypes.Structure):
  _fields_=[('tv_sec',ctypes.c_long),('tv_nsec',ctypes.c_long)]
 value=Timespec();libc=ctypes.CDLL(None,use_errno=True)
 if libc.syscall(228,0,ctypes.byref(value))!=0:raise OSError(ctypes.get_errno())
 return value.tv_sec*1000+value.tv_nsec/1e6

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
 fixture_before=time.time()*1000
 env={key:value for key,value in os.environ.items() if key!='LD_PRELOAD' and not key.startswith('ARENA_TEST_CLOCK_')}
 child_ms=float(subprocess.check_output([sys.executable,'-c','import time;print(time.time()*1000)'],env=env,text=True))
 fixture_after=time.time()*1000
 failure=dict(current_case=test.report.get('current_case'),original_publish_timeout=3,
  parent_fixture_civil_before_ms=fixture_before,parent_fixture_civil_after_ms=fixture_after,
  raw_unpreloaded_subprocess_civil_ms=child_ms,kernel_civil_ms=raw_civil_ms(),
  minimum_unpreloaded_ahead_ms=child_ms-fixture_after,maximum_unpreloaded_ahead_ms=child_ms-fixture_before,
  room_wire_probes={node:native_health(test,node) for node in test.room_roles})
 for role in ('auth','lobby','gateway',*test.room_roles):
  try:
   failure.setdefault('http',{})[role]=m.health_http(test.ports[role+'-health'])
   pid=test.children[role].process.pid
   environment=dict(value.split('=',1) for value in Path('/proc/'+str(pid)+'/environ').read_text().split('\\x00') if '=' in value)
   keys=('LD_PRELOAD','ARENA_TEST_CLOCK_REALTIME_NS','ARENA_TEST_CLOCK_MONOTONIC_NS')
   failure.setdefault('role_clock_environment',{})[role]={key:environment.get(key) for key in keys}
  except Exception as e:failure.setdefault('http',{})[role]=dict(error_type=type(e).__name__)
 (out/'live-clock.json').write_text(json.dumps(failure,indent=2)+'\\n')
''' + s[b:]
s=s.replace(' try:return original_run(test)\n except BaseException:\n  capture(test)\n  raise', ' try:\n  result=original_run(test)\n  capture(test)\n  return result\n except BaseException:\n  capture(test)\n  raise')
a=s.index('original_quiesce=m.Acceptance.no_ready_route_and_reversible_quiesce')
s=s[:a]+'raise SystemExit(m.main())\n'
p.write_text(s)
import ast;ast.parse(s)
p=Path('.cache/day34-real/restart-renewal/run-discovery-live.py');s=p.read_text().replace("if (out/'live-failure.json').exists():print((out/'live-failure.json').read_text())", "if (out/'live-clock.json').exists():print((out/'live-clock.json').read_text())")
p.write_text(s)
print('real wire status + same-host raw clock measurement ready')
from pathlib import Path
p=Path('.cache/day34-real/restart-renewal/discovery-live.py');s=p.read_text()
start=s.index('def wrapped(test,value,timeout=3,*,wait_ready=True):')
end=s.index('m.Acceptance.publish=wrapped')
new='''def capture(test):
 out=test.args.report.parent;out.mkdir(exist_ok=True,parents=True)
 failure=dict(current_case=test.report.get('current_case'),original_publish_timeout=3,
  observation_order=['native booleans captured while paused by GDB','HTTP config snapshots','independent health RPCs'])
 try:
  cmd=['gdb','-q','-nx','-batch','-p',str(test.children['lobby'].process.pid),'-ex','set pagination off',
   '-ex','source '+str(root/'.cache/day34-real/restart-renewal/discovery-gdb.py'),'-ex','detach']
  process=subprocess.run(cmd,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=15)
  (out/'gdb-lobby.log').write_text(process.stdout);failure['gdb_exit']=process.returncode
 except Exception as e:failure['gdb_error']=type(e).__name__
 for role in ('auth','lobby','gateway',*test.room_roles):
  try:failure.setdefault('http',{})[role]=m.health_http(test.ports[role+'-health'])
  except Exception as e:failure.setdefault('http',{})[role]=dict(error_type=type(e).__name__)
 for node in test.nodes:
  failure.setdefault('http',{})[node.name]=node.health()
  failure.setdefault('direct_rpc',{})[node.name]=asyncio.run(direct(test,node.port,'storage',test.other_token))
 failure['direct_rpc']['auth']=asyncio.run(direct(test,test.ports['auth'],'auth',test.auth_token))
 for node in test.room_roles:
  failure['direct_rpc'][node]=asyncio.run(direct(test,test.ports[node],'room',test.room_token))
 (out/'live-failure.json').write_text(json.dumps(failure,indent=2)+'\\n')
original_run=m.Acceptance.run
def wrapped_run(test):
 try:return original_run(test)
 except BaseException:
  capture(test)
  raise
m.Acceptance.run=wrapped_run
'''
s=s[:start]+new+s[end:]
s=s.replace('m.Acceptance.publish=wrapped\n','')
a=s.index('def repeat_quiesce(test):');b=s.index('m.Acceptance.no_ready_route_and_reversible_quiesce=repeat_quiesce')
s=s[:a]+'''def repeat_quiesce(test):
 results=[]
 for iteration in range(12):
  test.report['diagnostic_quiesce_iteration']=iteration+1
  unavailable=test.next_manifest(0)
  for node in unavailable['nodes']:node['ready']=False
  test.publish(unavailable,wait_ready=False)
  test.until(lambda:test.health('/health/ready')[0]==503,'all nodes offline readiness',1)
  test.publish(test.next_manifest(0))
  results.append(dict(iteration=iteration+1,version=test.gateway_version))
 result=original_quiesce(test)
 return dict(diagnostic_repeated_restore=results,ordinary_acceptance=False,**result)
'''+s[b:]
p.write_text(s)
import ast;ast.parse(s)
print('cache-only capture catches any real run exception; exact 3s restore retained')
from pathlib import Path
import subprocess, time, json, hashlib, os
root=Path.cwd(); out=root/'.cache/day34-authority'; tag='logging-'+time.strftime('%Y%m%d-%H%M%S'); report={'tag':tag,'source_before':{}}
for path in ['services/lobby/src/LobbyAuthority.cpp','services/lobby/src/RoomCoordinator.cpp','services/room/worker/src/RoomWorker.cpp']:
 report['source_before'][path]=hashlib.sha256((root/path).read_bytes()).hexdigest()
commands=[('build',['cmake','--build','build','--parallel','2','--target','arena_lobby_authority_tests','ArenaLobby'],600),('authority',[str(root/'build/tests/lobby/arena_lobby_authority_tests'),'--gtest_output=xml:'+str(out/(tag+'-authority.xml'))],120),('journey',['ctest','--test-dir','build','-R','^FullJourneyProductionGateway$','--output-on-failure','--output-junit',str(out/(tag+'-journey.xml'))],180)]
report['steps']=[]
for name,cmd,timeout in commands:
 log=out/(tag+'-'+name+'.log'); start=time.monotonic(); print(json.dumps({'start':name,'log':str(log.relative_to(root))}),flush=True)
 with log.open('w') as f:
  try: r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=timeout,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'}); status=r.returncode
  except subprocess.TimeoutExpired: status='timeout'
 report['steps'].append({'name':name,'argv':cmd,'exit':status,'seconds':time.monotonic()-start,'log':str(log.relative_to(root))})
 report['source_after']={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in report['source_before']}; report['source_stable']=report['source_before']==report['source_after']
 (out/(tag+'-evidence.json')).write_text(json.dumps(report,indent=2)); print(json.dumps(report['steps'][-1]),flush=True); print(log.read_text()[-6500:],flush=True)
 if status: raise SystemExit(1)
print(json.dumps({'passed':True,'source_stable':report['source_stable'],'evidence':str((out/(tag+'-evidence.json')).relative_to(root))}),flush=True)
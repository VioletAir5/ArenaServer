from pathlib import Path
files=['tools/runtime/RunServices.py','tests/lobby/ServiceStackFixture.py','tests/lobby/ServiceSupervisorTest.py','tests/lobby/SupervisedProcessIntegrationTest.py','tests/lobby/ServiceRestartAcceptanceTest.py','tests/lobby/LobbyProcessIntegrationTest.py','tests/lobby/ServiceBoundaryProcessTest.py','tests/storage/PersistentGatewayTest.py','tests/runtime/ConfigDiscoveryIntegrationTest.py','tests/room/FullJourneyIntegrationTest.py','tests/gateway/net/ApplicationLifecycleIntegrationTest.py']
for name in files:
 s=Path(name).read_text();compile(s,name,'exec')
 print('COMPILE',name)
 for i,line in enumerate(s.splitlines(),1):
  if any(x in line for x in ['four-process','four process','== 4',"('gateway','lobby','storage')",'("gateway", "lobby", "storage")','for role in ROLES','ARENA_ROOM_','room_inflight']):
   print(f'  {i}: {line}')
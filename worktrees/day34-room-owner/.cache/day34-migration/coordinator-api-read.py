import subprocess
for pat in ['StaleEpoch','startMigration(','CONFLICT','placement']:
 r=subprocess.run(['rg','-n','-F',pat,'services/lobby/src/RoomCoordinator.cpp'],text=True,capture_output=True)
 print(pat);print(r.stdout)
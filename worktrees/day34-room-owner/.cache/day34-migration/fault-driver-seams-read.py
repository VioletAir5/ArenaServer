import subprocess
for pat in ['progress(', 'dispatch(', 'pump(', 'ARENA_TEST', 'state.ready']:
 r=subprocess.run(['rg','-n','-F',pat,'services/lobby/src/RoomCoordinator.cpp'],text=True,capture_output=True)
 print(pat);print(r.stdout)
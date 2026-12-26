import subprocess
for pat in ['deactivate(', 'retire(', 'timeout{', 'room.drop', 'room.deactivate', 'room.retire']:
 r=subprocess.run(['rg','-n','-F',pat,'services/lobby/include/lobby/RoomClient.h','services/lobby/src/RoomClient.cpp','services/room/worker/src/RoomWorker.cpp'],text=True,capture_output=True)
 print(pat);print(r.stdout)
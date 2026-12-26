from pathlib import Path
import hashlib,json,subprocess
root=Path.cwd();p=root/'services/lobby/src/RoomCoordinator.cpp';plan=json.loads((root/'.cache/room-active-keys-proposal/plan.json').read_text()); assert hashlib.sha256(p.read_bytes()).hexdigest()==plan['source_sha256']
subprocess.run(['git','apply','.cache/room-active-keys-proposal/proposal.patch'],check=True)
print('Applied frozen-source proposal after matching SHA256')
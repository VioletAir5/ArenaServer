from pathlib import Path
import subprocess
for pat in ['RoomDirectoryError::StaleEpoch','migration.start','MigrationRequest']:
 r=subprocess.run(['rg','-n','-F',pat,'services/lobby'],text=True,capture_output=True)
 print(pat);print(r.stdout)
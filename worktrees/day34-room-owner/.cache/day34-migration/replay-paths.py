from pathlib import Path
import subprocess
names=subprocess.run(['rg','--files','services/room'],text=True,capture_output=True,check=True).stdout.splitlines()
print('\n'.join(name for name in names if 'Replay' in name or 'replay' in name))
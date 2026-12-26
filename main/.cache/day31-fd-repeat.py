from pathlib import Path
import subprocess
import json
import shutil
root=Path('/home/wzt/ArenaServer')
for index in range(3):
    r=subprocess.run(['python3','.cache/day31-pg-green.py'],cwd=root,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    report=json.loads((root/'build/tests/storage/deadline-cancellation-report.json').read_text())
    print('attempt',index+1,'passed',report['passed'],'case',report.get('current_case'))
    if r.returncode:
        shutil.copyfile(root/'build/tests/storage/deadline-cancellation-report.json',root/'build/tests/storage/day31-fd-ownership-red.json')
        print(json.dumps({k:v for k,v in report.items() if k.startswith('failure_')},indent=2))
        break
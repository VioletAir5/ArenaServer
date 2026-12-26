from pathlib import Path
import subprocess
main=Path('/home/wzt/ArenaServer');root=main/'.cache/worktrees/day32-config'
for name in ['RuntimeConfigParity','RuntimeConfigDiscovery']:
    command=['ctest','--test-dir',str(root/'build'),'-R','^'+name+'$','--output-on-failure']
    path=main/'.cache'/('day32-agent-'+name+'.log')
    print('Running '+' '.join(command),flush=True)
    with path.open('w') as log:
        result=subprocess.run(command,cwd=root,stdout=log,stderr=subprocess.STDOUT)
    print(path.read_text()[-12000:],flush=True)
    if result.returncode:raise SystemExit(result.returncode)
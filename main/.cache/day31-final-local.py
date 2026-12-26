from pathlib import Path
import subprocess
root=Path('/home/wzt/ArenaServer')
commands=[['python3','.cache/day31-pg-green.py'],['ctest','--test-dir','build','-R','RepositoryTransactionBoundary','--output-on-failure']]
for index,command in enumerate(commands):
    result=subprocess.run(command,cwd=root,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    (root/'build/tests/storage'/('day31-final-local-'+str(index)+'.log')).write_text(result.stdout)
    print(result.stdout[-4000:],flush=True)
    if result.returncode:
        raise SystemExit(result.returncode)
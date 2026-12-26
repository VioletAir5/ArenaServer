from pathlib import Path
import json,subprocess,time
root=Path.cwd()
out=root/'.cache/day34-real/source-audit-transition'
out.mkdir(parents=True,exist_ok=True)
commands=[('lint',['python3','tools/architecture/boundary_lint.py','--root',str(root),'--report',str(out/'lint.json')]),('contract',['python3','tests/architecture/BoundaryContractTest.py','--repository-root',str(root),'--report',str(out/'contract.json')])]
rows=[]
for name,cmd in commands:
 start=time.monotonic()
 with (out/(name+'.log')).open('w') as log:
  result=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=90)
 rows.append(dict(name=name,exit=result.returncode,seconds=time.monotonic()-start))
 print(json.dumps(rows[-1]),flush=True)
 print((out/(name+'.log')).read_text()[-2000:],flush=True)
 if result.returncode:break
(out/'evidence.json').write_text(json.dumps(dict(steps=rows,scope='architecture source checks for formatted Day34 source; performance/fault gates separate'),indent=2)+'\n')
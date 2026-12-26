from pathlib import Path
import subprocess,json,time,os
root=Path.cwd();out=root/'.cache/day34-real/resume-formatted-build';out.mkdir(parents=True,exist_ok=True)
cmd=['cmake','--build','build','--parallel','2']
start=time.monotonic()
with (out/'build.log').open('w') as f:
 try: status=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=1200).returncode
 except subprocess.TimeoutExpired: status=124
row=dict(command=cmd,exit=status,seconds=time.monotonic()-start)
(out/'evidence.json').write_text(json.dumps(row,indent=2)+'\n')
print(json.dumps(row),flush=True)
print((out/'build.log').read_text()[-7000:],flush=True)
raise SystemExit(status)
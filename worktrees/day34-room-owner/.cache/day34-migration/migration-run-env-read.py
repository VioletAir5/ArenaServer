from pathlib import Path
import json,os,subprocess
p=Path('.cache/day34-real/process-smoke-2/evidence.json');v=json.loads(p.read_text())
for k,x in v.items():
 if any(word in k for word in ('command','env','exit','start','end')):print(k, x if not isinstance(x,dict) else list(x))
print('LD_LIBRARY_PATH_current',os.environ.get('LD_LIBRARY_PATH',''))
for name in ('postgres','initdb','psql'):
 r=subprocess.run(['ldd','/home/wzt/ArenaServer/.cache/postgresql14/root/usr/lib/postgresql/14/bin/'+name],text=True,capture_output=True)
 print(name, '\n'.join(line for line in r.stdout.splitlines() if 'not found' in line))
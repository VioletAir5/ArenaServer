from pathlib import Path
import subprocess,json
r=Path.cwd();out=r/'.cache/day34-real/normal-final-inventory.json'
p=subprocess.run(['ctest','--test-dir','build','--show-only=json-v1'],capture_output=True,text=True,check=True)
d=json.loads(p.stdout);out.write_text(json.dumps(d,indent=2)+'\n')
large=[];skip=[]
for t in d['tests']:
 props={p['name']:p['value'] for p in t.get('properties',[])}
 if props.get('DISABLED'):skip.append(t['name'])
 if props.get('TIMEOUT',0)>=180:large.append(dict(name=t['name'],timeout=props['TIMEOUT']))
print(json.dumps(dict(total=len(d['tests']),disabled=skip,long=large),indent=2),flush=True)
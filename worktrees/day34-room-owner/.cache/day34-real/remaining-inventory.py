import json
from pathlib import Path
p=Path('.cache/day34-real/normal-full-20261104-005209/inventory.json'); d=json.loads(p.read_text())
for i,t in enumerate(d['tests'],1):
 if i>=1010:
  print(i,t['name'],[(r['name'],r['value']) for r in t.get('properties',[]) if r['name'] in ('TIMEOUT','DISABLED')])
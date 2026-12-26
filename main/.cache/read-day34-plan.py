from pathlib import Path
import json
p=Path('build/plan-64-audit.json');d=json.loads(p.read_text())
def visit(x):
 if isinstance(x,dict):
  if x.get('day')==34: print(json.dumps(x,ensure_ascii=False,indent=2)[:12000])
  else:
   for v in x.values():visit(v)
 elif isinstance(x,list):
  for v in x:visit(v)
visit(d)
from pathlib import Path
import json
source=json.loads(Path('build/plan-64-audit.json').read_text());rows=[]
def visit(v):
 if isinstance(v,dict):
  if isinstance(v.get('day'),int) and 41<=v['day']<=64:rows.append({k:v.get(k) for k in ('day','title','url')})
  else:
   for x in v.values():visit(x)
 elif isinstance(v,list):
  for x in v:visit(x)
visit(source);print(json.dumps(sorted(rows,key=lambda x:x['day']),ensure_ascii=False))
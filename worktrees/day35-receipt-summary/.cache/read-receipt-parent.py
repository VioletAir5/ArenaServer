from pathlib import Path
import json
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for p in (root/'.cache/receipt-summary-integrated').glob('**/*'):
 if p.suffix=='.json':
  try:d=json.loads(p.read_text())
  except Exception:continue
  print(p, 'keys=',list(d)[:30])
  if p.name in ['scope-audit.json','evidence.json','final-summary.json']:
   print(json.dumps(d,indent=2)[:6000])
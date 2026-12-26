from pathlib import Path
import json
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=r/'.cache/day35-observability/collector-real-bridge-47eda/run-20261105-205505';e=json.loads((p/'evidence.json').read_text())
print('EVIDENCE_KEYS',list(e));
for k,v in e.items():
 if k in ['commands','native','out','result','auto','bridge_result','state_dir','native_exit','seconds','run','run_command','physical','forced']:print(k,json.dumps(v)[:3500])
for q in [p/'bridge.log',r/'.cache/day35-observability/collector-real-bridge/run-20261105-195454/bridge.log']:
 print('\nLOG',q,'bytes',q.stat().st_size)
 lines=q.read_text().splitlines();print('\n'.join(lines[:8]));print('\n'.join(lines[-12:]));print('total_lines',len(lines))
print('\nSERVICE_HEADER')
for p in r.glob('services/lobby/**/*Service.h'):
 print(p.relative_to(r));
 for i,s in enumerate(p.read_text().splitlines()):
  if any(x in s for x in ['milliseconds','Poll','poll','probe']):print(i+1,s)
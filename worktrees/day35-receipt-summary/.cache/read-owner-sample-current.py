from pathlib import Path
import json
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
p=r/'.cache/day35-observability/perf-owner-47eda/sample-once.py';print('OLD_RUNNER',p);print(p.read_text())
p=r/'.cache/weak-record-release/weak-f0ba326f/evidence.json';e=json.loads(p.read_text());print('\nCURRENT_PARENT_KEYS',list(e));
for k in ['stage','source_commit','result','links','new_archive_hashes','summary_lines','diagnostic_raw_clocks']:
 v=e.get(k);print(k,json.dumps(v)[:7000])
print('\nCOMMANDS')
for x in e['commands']:
 if any(y in x.get('label','') for y in ['helper','diagnostic','native']):print(json.dumps(x)[:5500])
print('\nCURRENT_PARENT_FILES')
for p in sorted((r/'.cache/weak-record-release/weak-f0ba326f').iterdir()):
 if p.suffix in ['.json','.csv','.py'] or p.name in ['helper','measurement']:print(p.name)
from pathlib import Path
import json
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=r/'.cache/weak-record-release/weak-f0ba326f/native-release66-co128-manual2s.cpp';lines=p.read_text().splitlines()
print('HELPER END');print('\n'.join(f'{i+1}:{s}' for i,s in enumerate(lines) if i>len(lines)-130))
c=r/'.cache/day35-observability/perf-owner-47eda';print('OLD_EXTRA_PARSERS')
for p in c.glob('*.py'):print(p.name)
for p in c.glob('sample-*/*analysis*.json'):
 if p.name in ['partial-analysis.json','symbol-normalized-analysis.json']:
  print(p.name,list(json.loads(p.read_text()))[:20])
print('PERF_MAN')
for path in ['/usr/local/bin/perf','/usr/share/man/man1/perf-record.1.gz']:
 p=Path(path);print(path,p.exists())
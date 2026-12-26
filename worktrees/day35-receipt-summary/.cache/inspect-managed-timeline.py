from pathlib import Path
import csv,json,hashlib
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=r/'.cache/day35-managed-formal-entry';run=c/'run-smoke-20261105-234325';src=c/'managed-formal-entry.cpp'
print('SOURCE_SHA',hashlib.sha256(src.read_bytes()).hexdigest());print('EVIDENCE',(run/'evidence.json').read_text());print('CSV_FILES',[str(p) for p in run.rglob('*.csv')]);print('MONO_LOG_LINES')
lines=(run/'managed-entry.log').read_text().splitlines();print('LOG_LINES',len(lines));print('\n'.join(lines[:18]));print('\n'.join(lines[-35:]))
print('SOURCE_CONFIG_HITS')
for i,s in enumerate(src.read_text().splitlines()):
 if any(x in s for x in ['sample(','run_for','Config','tick','phase','resources','receipt','limit','warmStart','CAPTURE','retention','archive','duration','Playing','Playing','CHECKPOINT','HOL']):
  if not (s.strip().startswith('//') and len(s)>150):print(f'{i+1}:{s}')
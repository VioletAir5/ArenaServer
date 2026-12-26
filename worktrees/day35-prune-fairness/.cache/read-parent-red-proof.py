from pathlib import Path
import json
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');base=r/'.cache/day35-observability/mailbox-pressure-validation';p=base/'build-red-20261105-232332/evidence.json';e=json.loads(p.read_text());print('PARENT_KEYS',list(e));print('CLOSURE',e.get('closure'));print('STATE',e.get('state'));print('SOURCE_KEYS',len(e.get('source_before',{})));print('FORMAL',len(e.get('formal_before',{})),'INPUTS',len(e.get('inputs_before',{})))
for key in ['normal_actual_compile_commands','actual_compile_commands']:
 for x in e.get(key,[]):
  if ('RoomCoordinatorTest.cpp' in str(x)):print('COMMAND',key,json.dumps(x))
p=base/'green62-20261105-232843/derived-audit.json';d=json.loads(p.read_text());print('AUDIT_KEYS',list(d));print(json.dumps({k:v for k,v in d.items() if k not in ['fresh_header_compile_mapping','source_before','artifacts_before','inputs_before']},indent=2)[:5000])
from pathlib import Path
import json
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=r/'.cache/day35-observability/collector-real-bridge-f0ba';p=json.loads((c/'plan.json').read_text());e=json.loads(Path(p['future_parent']).read_text())
print('PARENT_KEYS',list(e))
for k in ['stage','source_commit','forced','pid_gone','physical_closed','source_hashes','artifacts','inherited','new_archive_hashes','source_archive','source_archive_sha','DSOs']:
 v=e.get(k);print(k,'size'+str(len(v)) if isinstance(v,(dict,list)) else str(v))
print('PIN_FILE_SHA')
import hashlib
for x in [c/'plan.json',c/'bridge.py',c/'collector-real-bridge.cpp',c/'build-20261105-223342/evidence.json',c/'run-20261105-223409/evidence.json',Path(p['future_parent']),Path(p['parent_link_closure'])]:print(x,hashlib.sha256(x.read_bytes()).hexdigest())
print('ROOT_STATE_PATHS')
print('\n'.join(str(x) for x in (c/'run-20261105-223409/state').iterdir()))
print('STORE_SOURCES')
for rel in ['services/lobby/src/ReplayArchiveStore.cpp','shared/src/persistence/AtomicJournal.cpp']:
 lines=(r/rel).read_text().splitlines()
 for i,s in enumerate(lines):
  if any(w in s for w in ['fsync(','fdatasync(','syncDirectory','O_DIRECTORY','create_directories']):print(rel,i+1,s)
from pathlib import Path
import hashlib,json
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');pc=r/'.cache/weak-record-release/weak-f0ba326f';bp=json.loads((r/'.cache/day35-observability/collector-real-bridge-f0ba/plan.json').read_text());pa=json.loads((pc/'evidence.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
print('ELF',sha(pc/'helper'));print('CPP',sha(pc/'native-release66-co128-manual2s.cpp'));print('COUNTS',pa['source_commit'],len(pa['artifacts']),len(pa['source_hashes']));print('ARCHIVE_EQUAL',{Path(p).name:v for p,v in bp['current_f0ba_new_archives'].items()}==pa['new_archive_hashes']);print('DSO_COUNT',len(bp['expected_DSOs']))
for p,v in bp['expected_DSOs'].items():
 if pa['artifacts'].get(p)!=v:print('DSO_UNALIASED',p,'actualsha',sha(p),'want',v,'RESOLVED_MATCHES',[(a,h) for a,h in pa['artifacts'].items() if Path(a).resolve()==Path(p).resolve()])
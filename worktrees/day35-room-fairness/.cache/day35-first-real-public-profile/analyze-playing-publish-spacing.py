from collections import defaultdict
from datetime import datetime
from pathlib import Path
from math import ceil
import json,re,sys,hashlib

run=Path(sys.argv[1])
evidence=json.loads((run/'evidence.json').read_text())
root=Path(evidence['root'])
closed=json.loads((run/'runtime-audit-splice.json').read_text())
assert closed['fixture_closed'] and closed['all_known_owned_births_gone']
phase=re.compile(r'event=room_phase .*room_id=(\d+) phase=Playing tick=(\d+)')
tick=re.compile(r'event=room_tick room_id=(\d+) incarnation=\d+ tick=(\d+)')
starts={}
ticks=defaultdict(list)
for file in sorted((root/'logs').glob('lobby*.log')):
 for line in file.read_text().splitlines():
  if m:=phase.search(line): starts.setdefault(int(m[1]),int(m[2]))
  if m:=tick.search(line):
   t=datetime.fromisoformat(line[1:24])
   ticks[int(m[1])].append((int(m[2]),t))
playing={r:[(n,t) for n,t in ticks[r] if n>=first] for r,first in starts.items()}
pairs=sorted(round((t2-t1).total_seconds()*1000,3) for items in playing.values() for (n1,t1),(n2,t2) in zip(items,items[1:]) if n2==n1+1)
times=[t for items in playing.values() for _,t in items]
p=lambda q: pairs[ceil(len(pairs)*q)-1] if pairs else None
output={'scope':'Uninstrumented normal pre-measurement public setup only. Consecutive room tick publication log wall timestamps after Playing; neither scheduled-due final ACK latency nor fixed-cohort throughput.','rooms_with_at_least_two_playing_ticks':sum(len(x)>=2 for x in playing.values()),'consecutive_pairs':len(pairs),'playing_log_span_seconds':(max(times)-min(times)).total_seconds() if times else 0,'logged_playing_ticks_in_observed_rooms':len(times),'p50_consecutive_publish_ms':p(.50),'p95_consecutive_publish_ms':p(.95),'p99_consecutive_publish_ms':p(.99),'pairs_at_most_50ms':sum(x<=50 for x in pairs)}
if len(sys.argv)>2 and sys.argv[2]=='write':
 (run/'playing-publish-spacing-audit.json').write_text(json.dumps(output,indent=2)+'\n')
print(json.dumps(output))

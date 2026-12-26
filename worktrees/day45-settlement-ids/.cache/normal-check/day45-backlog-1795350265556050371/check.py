from collections import defaultdict, Counter
from pathlib import Path
import json,re,sys,statistics,math
run,out=map(Path,sys.argv[1:])
client=run/'full/client'
rows=list(map(json.loads,(client/'cohorts.jsonl').read_text().splitlines()))
rows.sort(key=lambda e:e['cohort'])
origin=rows[0]['due_ns']
tick_pattern=re.compile(r'event=room_tick room_id=(\d+) incarnation=(\d+) tick=(\d+).*durable_ack_mono_ns=(\d+)')
phase_pattern=re.compile(r'event=room_phase match_id=(\d+) room_id=(\d+) phase=(\w+) tick=(\d+)')
ticks=defaultdict(list); batches=defaultdict(set); room_phases=defaultdict(dict)
W=100_000_000_000
def bucket(ns): return (ns-origin)//W
def percentile(values,p=95):
 vals=sorted(values); return vals[math.ceil(len(vals)*p/100)-1] if vals else None
for line in (run/'full/fixture-logs/lobby-1.log').open():
 if m:=tick_pattern.search(line):
  room,inc,n,stamp=map(int,m.groups())
  ticks[room].append((n,stamp)); batches[stamp].add(room)
 elif m:=phase_pattern.search(line):
  match,room,phase,n=m.groups()
  room_phases[int(room)][phase]=int(n)
live_rooms=Counter(); rooms_by_sec=defaultdict(set); ack_batch=defaultdict(list)
ack_gap=defaultdict(list)
for stamp,rooms in batches.items(): ack_batch[bucket(stamp)].append(len(rooms))
for room,items in ticks.items():
 phase=room_phases[room]
 by_tick=dict(items)
 if phase.get('Playing') in by_tick and phase.get('Settling') in by_tick:
  start=by_tick[phase['Playing']]-origin; finish=by_tick[phase['Settling']]-origin
  for sec in range(max(0,start//1_000_000_000),(finish//1_000_000_000)+1):
   rooms_by_sec[sec].add(room)
 for (t1,n1),(t2,n2) in zip(items,items[1:]):
  if t2==t1+1:
   ack_gap[bucket(n2)].append(n2-n1)

rpc_counts=defaultdict(Counter); rpc_lats=defaultdict(lambda:defaultdict(list))
batch_journeys=defaultdict(Counter)
for row in rows:
 cohort=row['cohort']; batch_journeys[bucket(row['due_ns'])][row['result'].get('reason','passed')]+=1
 p=client/str(cohort)/'requests.jsonl'
 with p.open() as reader:
  for raw in reader:
   event=json.loads(raw)
   stamp=event.get('send_started_ns')
   if stamp is None: continue
   key=bucket(stamp); phase=event['phase']
   rpc_counts[key][phase]+=1
   if event.get('reply_received_ns') is not None:
    rpc_lats[key][phase].append(event['reply_received_ns']-stamp)

def ms(ns):
 return round(ns/1e6,2) if ns is not None else None
report={}
for key,journeys in sorted(batch_journeys.items()):
 batch=ack_batch[key]
 report[str(key*50)]={
   'finish_by_admission_bucket':dict(journeys),
   'planned_interval_seconds':100,
   'batch_ack_observations':len(batch),
   'mean_distinct_rooms_per_ack_timestamp':round(statistics.mean(batch),3),
   'distinct_rooms_per_ack_p95':percentile(batch),
   'finished_playing_room_population_p95':percentile([len(rooms_by_sec[s]) for s in range(key*100,(key+1)*100)]),
   'successive_tick_gap_p95_ms':ms(percentile(ack_gap[key])),
   'request_counts':dict(rpc_counts[key]),
   'input_rtt_p95_ms':ms(percentile(rpc_lats[key]['inputs'])),
   'room_status_rtt_p95_ms':ms(percentile(rpc_lats[key]['room_status'])),
 }
for group in ('0','350','500','600','650','700','750','800'):
 print(group,json.dumps(report[group]))
summary={'scope':'closed original run; 100s buckets using local trusted monotonic timestamps',
         'coverage':{'terminal_cohorts':len(rows),'unique_durable_ack_stamps':len(batches),
                     'room_ticks':sum(len(x) for x in ticks.values())},
         'intervals':report,
         'leaf_limits':['Equal monotonic ACK stamps approximate groups, not underlying WAL stage decomposition.',
                        'The playing population includes only rooms with both observed transitions.',
                        'Latency cohorts are bucketed by send time; journey counts by planned admission.']}
(out/'correlation.json').write_text(json.dumps(summary,indent=2)+'\n')

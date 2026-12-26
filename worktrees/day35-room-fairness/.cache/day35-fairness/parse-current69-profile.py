from pathlib import Path
import json,re,collections
root=Path.cwd();out=root/'.cache/day35-fairness/current69-native-profile-20261104-203435'
e=json.loads((out/'evidence.json').read_text());pid=e['native_pid']
header=re.compile(r'^(.*?)\s+(\d+)\s+(\d+\.\d+):\s+(\d+)\s+(\S+):\s*$')
samples=[];cur=None
for line in (out/'perf-script.log').read_text().splitlines():
 m=header.match(line)
 if m:
  if cur:samples.append(cur)
  cur=dict(tid=int(m[2]),time=float(m[3]),period=int(m[4]),frames=[])
 elif cur and line.startswith('\t'):
  m=re.match(r'\s*([0-9a-f]+)\s+(.*)\s+\((.*)\)\s*$',line)
  if m:cur['frames'].append(dict(ip=int(m[1],16),symbol=re.sub(r'\[abi:[^\]]+\]','',m[2]),dso=m[3]))
if cur:samples.append(cur)
assert len(samples)==876,len(samples)
main=[s for s in samples if s['tid']==pid]
prefixes={
 'authority_transact':'service::lobby::LobbyAuthority::State::transact(',
 'authority_working':'service::lobby::LobbyAuthority::State::working(',
 'authority_freeze':'service::lobby::LobbyAuthority::State::freeze(',
 'validMetadata':'service::lobby::(anonymous namespace)::validMetadata(',
 'validateFrozen':'service::lobby::LobbyAuthority::State::validateFrozen(',
 'registry_checkpoint':'service::lobby::OnlineRegistry::checkpoint(',
 'registry_restore':'service::lobby::OnlineRegistry::restore(',
 'pure_registry_validate':'service::lobby::(anonymous namespace)::validateRegistryCheckpoint(',
 'core_encode':'service::lobby::encodeCoreCheckpoint(',
 'core_decode':'service::lobby::(anonymous namespace)::decodeCore(',
 'projectImages':'service::lobby::(anonymous namespace)::projectImages(',
 'migration_plan':'service::lobby::RoomMigration::plan(',
 'migration_publish':'service::lobby::RoomMigration::publish(',
 'journal_process':'arena::persistence::AtomicJournal::State::process(',
 'coordinator_pass':'service::lobby::RoomCoordinator::State::pass(',
 'scheduler_refresh':'service::lobby::LobbyAuthority::State::refreshSchedules(',
 'scheduler_ack':'service::lobby::LobbyAuthority::State::completeScheduling(',
 'coordinator_schedule':'service::lobby::RoomCoordinator::State::schedule(',
 'coordinator_worker':'service::lobby::RoomCoordinator::State::worker(',
 'coordinator_eligible':'service::lobby::RoomCoordinator::State::eligible(',
 'roomclient_nodes':'service::lobby::RoomClient::nodes(',
 'roomclient_nodeof':'service::lobby::RoomClient::nodeOf(',
 'coordinator_hint_reconcile':'service::lobby::RoomCoordinator::State::reconcileHints(',
 'coordinator_hint_cleanup':'service::lobby::RoomCoordinator::State::cleanup(',
 'room_kernel':'service::room::RoomRuntime::step(',
}
def weighted(rows):return sum(r['period'] for r in rows)
total=weighted(samples);mtotal=weighted(main)
leaf=collections.Counter()
for s in samples:
 if s['frames']:leaf[re.sub(r'\+0x[0-9a-f]+$','',s['frames'][0]['symbol'])]+=s['period']
incl={}
for k,p in prefixes.items():
 selected=[s for s in samples if any(f['symbol'].startswith(p) for f in s['frames'])]
 incl[k]=dict(samples=len(selected),cycles=weighted(selected),percent_all=100*weighted(selected)/total)
known=lambda s:any(f['symbol'].startswith(('service::','arena::')) for f in s['frames'])
covered=[s for s in main if known(s)]
junk=[s for s in main if any(f['ip']<65536 or f['symbol'].startswith('0x') for f in s['frames'])]
none=[s for s in main if not known(s)]
seconds=(e['perf_finished_monotonic_ns']-e['perf_started_monotonic_ns'])/1e9
cpu=[]
for tid,a in e['task_cpu_after'].items():
 b=e['task_cpu_before'].get(tid)
 if b:
  user=(a['user_ticks']-b['user_ticks'])/e['clock_ticks_per_second'];system=(a['system_ticks']-b['system_ticks'])/e['clock_ticks_per_second']
  cpu.append(dict(tid=tid,name=a['name'],user_seconds=user,system_seconds=system,cpu_percent_one_core=100*(user+system)/seconds))
summary=dict(total_samples=len(samples),total_cycles=total,lost_samples=0,main_samples=len(main),main_cycles_percent=100*mtotal/total,main_known_source_stack_samples=len(covered),main_known_source_stack_cycles_percent=100*weighted(covered)/mtotal,main_without_known_source_stack_samples=len(none),main_without_known_source_stack_cycles_percent=100*weighted(none)/mtotal,main_junk_or_unknown_chain_samples=len(junk),main_junk_or_unknown_chain_cycles_percent=100*weighted(junk)/mtotal,cpu_window_seconds=seconds,cpu=sorted(cpu,key=lambda r:-r['cpu_percent_one_core']),inclusive_source_frames=incl,leaf_top=[dict(symbol=k,cycles=v,percent_all=100*v/total) for k,v in leaf.most_common(15)],caveat='FP unresolved/invalid stacks make inclusive symbol membership lower bounds only. Inclusive percentages overlap and must not be summed; leaf periods are disjoint. Main-source coverage uses actual frame prefixes, not nested C++ type-name substring membership.')
phase_prefixes=[prefixes[x] for x in ('authority_transact','coordinator_pass','scheduler_refresh','scheduler_ack')]
phase=[r for r in main if any(f['symbol'].startswith(tuple(phase_prefixes)) for f in r['frames'])]
summary['main_broad_phase_cycles_coverage_percent']=100*weighted(phase)/mtotal
for label,parent in [('append','service::lobby::LobbyAuthority::State::appendRoomCutoffs('),('reconcile','service::lobby::LobbyAuthority::State::reconcileTransports('),('freeze','service::lobby::LobbyAuthority::State::freeze(')]:
 rows=[r for r in main if any(f['symbol'].startswith(prefixes['registry_checkpoint']) for f in r['frames']) and any(f['symbol'].startswith(parent) for f in r['frames'])]
 summary.setdefault('checkpoint_caller_inclusive_lower_bounds',{})[label]=dict(samples=len(rows),percent_all=100*weighted(rows)/total)
(out/'offline-profile-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps({k:v for k,v in summary.items() if k not in ('leaf_top','inclusive_source_frames')},indent=2))
print('inclusive source frame lower bounds:')
print(json.dumps(incl,indent=2))
print('leaf top:')
for row in summary['leaf_top']:print(f"{row['percent_all']:.2f}% "+row['symbol'][:180])

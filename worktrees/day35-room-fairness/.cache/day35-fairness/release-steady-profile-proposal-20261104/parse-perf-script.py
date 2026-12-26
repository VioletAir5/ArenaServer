from pathlib import Path
import json,re,collections
root=Path.cwd();out=root/'.cache/day35-fairness/release4dea-unscored-steady-profile-20261104-223944'
e=json.loads((out/'evidence.json').read_text());audit=json.loads((out/'derived-profile-audit.json').read_text());assert audit['commands'][-1]['label']=='perf-script' and audit['commands'][-1]['exit_code']==0
header=re.compile(r'^(.*?)\s+(\d+)\s+(\d+\.\d+):\s+(\d+)\s+(\S+):\s*$');samples=[];current=None
for line in (out/'perf-script.derived.log').read_text().splitlines():
 m=header.match(line)
 if m:
  if current:samples.append(current)
  current=dict(tid=int(m[2]),time=float(m[3]),period=int(m[4]),frames=[])
 elif current and line.startswith('\t'):
  m=re.match(r'\s*([0-9a-f]+)\s+(.*)\s+\((.*)\)\s*$',line)
  if m:current['frames'].append(dict(ip=int(m[1],16),symbol=re.sub(r'\[abi:[^\]]+\]','',m[2]),dso=m[3]))
if current:samples.append(current)
assert len(samples)==audit['data_section']['sample_records']==375,len(samples)
assert all(s['frames'] and s['period']>0 for s in samples)
P={
 'authority_transact':'service::lobby::LobbyAuthority::State::transact(',
 'working':'service::lobby::LobbyAuthority::State::working(',
 'freeze':'service::lobby::LobbyAuthority::State::freeze(',
 'validMetadata':'service::lobby::(anonymous namespace)::validMetadata(',
 'validateFrozen':'service::lobby::LobbyAuthority::State::validateFrozen(',
 'registry_checkpoint':'service::lobby::OnlineRegistry::checkpoint(',
 'registry_restore':'service::lobby::OnlineRegistry::restore(',
 'registry_validate':'service::lobby::(anonymous namespace)::validateRegistryCheckpoint(',
 'core_encode':'service::lobby::encodeCoreCheckpoint(',
 'core_decode':'service::lobby::(anonymous namespace)::decodeCore(',
 'projectImages':'service::lobby::(anonymous namespace)::projectImages(',
 'migration_plan':'service::lobby::RoomMigration::plan(',
 'migration_publish':'service::lobby::RoomMigration::publish(',
 'journal_process':'arena::persistence::AtomicJournal::State::process(',
 'journal_run':'arena::persistence::AtomicJournal::State::run(',
 'co_pass':'service::lobby::RoomCoordinator::State::pass(',
 'co_schedule':'service::lobby::RoomCoordinator::State::schedule(',
 'co_worker':'service::lobby::RoomCoordinator::State::worker(',
 'co_eligible':'service::lobby::RoomCoordinator::State::eligible(',
 'roomclient_nodes':'service::lobby::RoomClient::nodes(',
 'co_hints':'service::lobby::RoomCoordinator::State::reconcileHints(',
 'co_cleanup':'service::lobby::RoomCoordinator::State::cleanup(',
 'schedule_refresh':'service::lobby::LobbyAuthority::State::refreshSchedules(',
 'schedule_ack':'service::lobby::LobbyAuthority::State::completeScheduling(',
 'room_kernel':'service::room::RoomRuntime::step(',
}
weight=lambda rows:sum(s['period'] for s in rows)
main=[s for s in samples if s['tid']==e['native_pid']];total=weight(samples);mtotal=weight(main)
known=lambda s:any(f['symbol'].startswith(('service::','arena::')) for f in s['frames'])
rooted=lambda s:any(re.match(r'^(main|_start)(\+0x[0-9a-f]+)?$',f['symbol']) for f in s['frames'])
unknown=lambda s:any(f['ip']<65536 or f['symbol'].startswith(('0x','[unknown]')) or f['dso']=='[unknown]' for f in s['frames'])
def portion(rows,denom):return dict(samples=len(rows),period_weight=weight(rows),percent=100*weight(rows)/denom if denom else None)
def leaf(rows):
 counter=collections.Counter()
 for s in rows:counter[re.sub(r'\+0x[0-9a-f]+$','',s['frames'][0]['symbol'])]+=s['period']
 den=weight(rows)
 return [dict(symbol=k,period_weight=v,percent=100*v/den) for k,v in counter.most_common(25)]
inclusive={}
for label,prefix in P.items():
 selected=[s for s in samples if any(f['symbol'].startswith(prefix) for f in s['frames'])]
 owner=[s for s in selected if s['tid']==e['native_pid']]
 inclusive[label]=dict(all=portion(selected,total),owner=portion(owner,mtotal))
thread_rows=[]
for tid in sorted({s['tid'] for s in samples}):
 rows=[s for s in samples if s['tid']==tid];roots=collections.Counter()
 for s in rows:
  for f in s['frames']:
   if f['symbol'].startswith(('service::','arena::')):
    roots[re.sub(r'\+0x[0-9a-f]+$','',f['symbol'])]+=s['period'];break
 journal=[s for s in rows if any(f['symbol'].startswith((P['journal_process'],P['journal_run'])) for f in s['frames'])]
 thread_rows.append(dict(tid=tid,samples=len(rows),period_weight=weight(rows),percent_all=100*weight(rows)/total,journal_process_or_run_samples=len(journal),source_root_nearest_sample_ip=[dict(symbol=k,period_weight=v) for k,v in roots.most_common(5)],leaf=leaf(rows)[:10]))
first=min(s['time'] for s in samples);last=max(s['time'] for s in samples)
native=json.loads((out/'native-offline-summary.json').read_text())
summary=dict(scope='SCRIPT-DECODED partial attribution: normal perf-script exit0; report reader SIGSEGV(-11) remains a verification gap. Not report+script fully verified profile, no SLO claim.',native_pid=e['native_pid'],total_samples=len(samples),total_period_weight=total,lost_records=audit['data_section']['lost_records'],lost_samples=audit['data_section']['total_lost'],first_perf_timestamp_seconds=first,last_perf_timestamp_seconds=last,sample_timestamp_span_seconds=last-first,owner=portion(main,total),owner_source_frame_coverage=portion([s for s in main if known(s)],mtotal),owner_rooted_main_or_start=portion([s for s in main if rooted(s)],mtotal),owner_unknown_or_low_frame=portion([s for s in main if unknown(s)],mtotal),inclusive= inclusive,owner_leaf_disjoint=leaf(main),all_leaf_disjoint=leaf(samples),sampled_threads=thread_rows,cpu=native['cpu'],cpu_window_seconds=native['cpu_window_seconds'],clock_steps_over_1ms=native['clock_steps_over_1ms'],limits=['Percent denominators are sampled period weights, not nanoseconds of exact per-call work; user-only CPU sampling excludes kernel time.','Inclusive parent+child memberships overlap; do not add. Leaf IP groups are disjoint.','Project Release CFI+symtab lacks project debug_info. Fully rooted stacks do not recover inlined functions; absence of a symbol is not zero cost.','49Hz8s only375samples; exact per-candidate/canonical-tick phase times require a separate observer, not fabricated from snapshot poll.','RT-MONO negative854.3ms step lies within profile; MONO-RAW stable<=0.333ms; all1000epoch1/zerohandoff do not erase clock confound.','Original perf record -2 deliberateSIGINT, runnerexit1 and artifactfalse retained; reportreader-11 is tool failure, not Arena product crash.'])
(out/'script-only-profile-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps({k:v for k,v in summary.items() if k not in ('inclusive','owner_leaf_disjoint','all_leaf_disjoint','sampled_threads','cpu','limits')},indent=2))
print('inclusive all% owner% samples')
for label,item in inclusive.items():
 if item['all']['samples']:print(label,round(item['all']['percent'],3),round(item['owner']['percent'],3),item['all']['samples'])
print('owner leaf disjoint top15')
for row in summary['owner_leaf_disjoint'][:15]:print(round(row['percent'],3),row['symbol'][:180])
print('thread source membership')
for t in thread_rows:print(t['tid'],t['samples'],t['journal_process_or_run_samples'],[(r['symbol'][:140],r['period_weight']) for r in t['source_root_nearest_sample_ip'][:3]])
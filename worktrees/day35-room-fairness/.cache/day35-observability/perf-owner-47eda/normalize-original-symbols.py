from pathlib import Path
import json,re,collections,hashlib,csv
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=root/'.cache/day35-observability/perf-owner-47eda/sample-20261105-205900';e=json.loads((p/'evidence.json').read_text())
header=re.compile(r'^(.*?)\s+(\d+)\s+(\d+)\.(\d+):\s+(\d+)\s+(\S+):\s*$');frame=re.compile(r'\s*([0-9a-f]+)\s+(.*)\s+\((.*)\)\s*$');rows=[];current=None
for line in (p/'perf-script.partial.log').read_text().splitlines():
 m=header.match(line)
 if m:
  if current:rows.append(current)
  current={'tid':int(m[2]),'ns':int(m[3])*10**9+int(m[4].ljust(9,'0')[:9]),'period':int(m[5]),'frames':[]}
 elif current and line.startswith('\t'):
  m=frame.match(line)
  if m:current['frames'].append({'ip':int(m[1],16),'symbol':re.sub(r'\+0x[0-9a-fA-F]+$','',m[2]),'dso':m[3]})
if current:rows.append(current)
window=[s for s in rows if e['derived_window']['start_ns']<=s['ns']<=e['derived_window']['end_ns']];total=sum(s['period'] for s in window);assert len(rows)==1533 and len(window)==362
leaf=collections.Counter();inc=collections.Counter();samples=collections.Counter()
for s in window:
 leaf[s['frames'][0]['symbol'] if s['frames'] else '[missing frame]']+=s['period']
 for key in {f['symbol'] for f in s['frames']}:
  inc[key]+=s['period'];samples[key]+=1
def rank(c):return [{'symbol':k,'samples_with_symbol':samples[k] if c is inc else None,'user_cycle_weight':v,'percent':100*v/total} for k,v in c.most_common(50)]
predicates={
 'authority_batch_dispose':lambda x:'std::_Sp_counted_ptr_inplace<service::lobby::LobbyAuthority::State::Batch,' in x and '::_M_dispose()' in x,
 'journal_snapshot_dispose':lambda x:'std::_Sp_counted_ptr_inplace<arena::persistence::AtomicJournal::Snapshot,' in x and '::_M_dispose()' in x,
 'authority_tx':lambda x:x.startswith('service::lobby::LobbyAuthority::State::transact('),
 'authority_pump':lambda x:x.startswith('service::lobby::LobbyAuthority::State::pump('),
 'authority_ack_lambda':lambda x:'LobbyAuthority::State::admit(' in x and 'std::_Function_handler' in x,
 'journal_deliver_handler':lambda x:x.startswith('boost::asio::detail::executor_op<arena::persistence::AtomicJournal::State::deliver('),
 'co_pass':lambda x:x.startswith('service::lobby::RoomCoordinator::State::pass('),
 'co_schedule':lambda x:x.startswith('service::lobby::RoomCoordinator::State::schedule('),
 'co_work_view':lambda x:x.startswith('service::lobby::RoomCoordinator::State::schedulingWork('),
 'native_rpc_any':lambda x:'arena::internal_rpc::' in x or 'service::lobby::RoomClient::' in x,
 'typed_wire_parse':lambda x:x.startswith('service::room::wire::parseMessage(')}
selected={}
for k,test in predicates.items():
 hit=[s for s in window if any(test(f['symbol']) for f in s['frames'])]
 selected[k]={'samples':len(hit),'user_cycle_weight':sum(s['period'] for s in hit),'inclusive_percent':100*sum(s['period'] for s in hit)/total}
both=[s for s in window if any(predicates['authority_batch_dispose'](f['symbol']) for f in s['frames']) and any(predicates['journal_snapshot_dispose'](f['symbol']) for f in s['frames'])]
raw=list(csv.DictReader((p/'raw-clocks-owner-ticks.csv').open()));raw=[x for x in raw if e['derived_window']['start_ns']<=int(x['mono_ns'])<=e['derived_window']['end_ns']]
off=[int(x['realtime_ns'])-int(x['mono_ns']) for x in raw];steps=[b-a for a,b in zip(off,off[1:])]
result={'scope':'Normalized same original record/script only; original perf -15 and tool-gap retained. Inclusive memberships overlap; offsets stripped and each symbol counted at most once per sample.','source_commit':e['source_commit'],'sampled_TID':e['native_pid'],'window_samples':len(window),'window_user_cycle_weight':total,'leaf_disjoint_normalized':rank(leaf),'inclusive_selected_not_additive':selected,'batch_and_journal_dispose_overlap':{'samples':len(both),'percent':100*sum(s['period'] for s in both)/total},'inclusive_normalized_project_or_handler':[x for x in rank(inc) if any(k in x['symbol'] for k in ['arena::','service::','Harness::'])], 'raw_window':{'samples':len(raw),'rt_minus_mono_min_step_ns':min(steps,default=None),'rt_minus_mono_max_step_ns':max(steps,default=None),'owner_utime_ticks_delta':int(raw[-1]['owner_utime_ticks'])-int(raw[0]['owner_utime_ticks']) if raw else None,'owner_stime_ticks_delta':int(raw[-1]['owner_stime_ticks'])-int(raw[0]['owner_stime_ticks']) if raw else None,'tick_interval_is_sampled_not_original_exact_window':True},'raw_nearest_project_classification_limit':'Harness category includes outer Harness ancestry when typed std/Asio handler names hide inner source; never interpret as Harness.sample work.','record_sha':hashlib.sha256((p/'perf.data').read_bytes()).hexdigest()}
(p/'symbol-normalized-analysis.json').write_text(json.dumps(result,indent=2)+'\n')
print('COUNTS',len(window),'WEIGHT',total,'OVERLAP',result['batch_and_journal_dispose_overlap']);print('LEAF');[print(round(x['percent'],3),x['symbol'][:210]) for x in result['leaf_disjoint_normalized'][:10]];print('INCLUSIVE_SELECTED',json.dumps(selected,indent=2));print('RAW',result['raw_window']);print('OUTPUT_SHA',hashlib.sha256((p/'symbol-normalized-analysis.json').read_bytes()).hexdigest())
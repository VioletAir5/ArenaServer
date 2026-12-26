from pathlib import Path
import json,re,collections,hashlib
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observability/perf-owner-47eda/sample-20261105-205900');e=json.loads((p/'evidence.json').read_text());n=json.loads((p/'symbol-normalized-analysis.json').read_text());h=re.compile(r'^(.*?)\s+(\d+)\s+(\d+)\.(\d+):\s+(\d+)\s+(\S+):\s*$');f=re.compile(r'\s*([0-9a-f]+)\s+(.*)\s+\((.*)\)\s*$');rows=[];s=None
for line in (p/'perf-script.partial.log').read_text().splitlines():
 m=h.match(line)
 if m:
  if s:rows.append(s)
  s={'ns':int(m[3])*10**9+int(m[4].ljust(9,'0')[:9]),'period':int(m[5]),'frames':[]}
 elif s and line.startswith('\t'):
  m=f.match(line)
  if m:s['frames'].append(re.sub(r'\+0x[0-9a-fA-F]+$','',m[2]))
if s:rows.append(s)
rows=[x for x in rows if e['derived_window']['start_ns']<=x['ns']<=e['derived_window']['end_ns']];assert len(rows)==362
leaf_counts=collections.Counter(x['frames'][0] if x['frames'] else '[missing frame]' for x in rows)
leaves=[]
for x in n['leaf_disjoint_normalized'][:5]:leaves.append(dict(x,raw_samples=leaf_counts[x['symbol']]))
def hit(token):return [x for x in rows if any(token in f and '_M_dispose' in f for f in x['frames'])]
def portion(x):return {'raw_samples':len(x),'cycle_period_weight':sum(r['period'] for r in x),'inclusive_cycle_percent':100*sum(r['period'] for r in x)/n['window_user_cycle_weight']}
journal=hit('AtomicJournal::Snapshot');authority=hit('LobbyAuthority::Snapshot');batch=hit('LobbyAuthority::State::Batch')
wal_tree=[x for x in journal if any('std::_Rb_tree<std::__cxx11::basic_string' in f and '_M_erase' in f for f in x['frames'])]
route_tree=[x for x in authority if any('std::_Rb_tree<service::lobby::RoomIdentity' in f and 'RoomRouteRecord' in f and '_M_erase' in f for f in x['frames'])]
result={'scope':'Short factual source/lifetime audit of the same partial perf record; no new native execution, original -15 retained.',
'window_samples':362,'window_user_cycle_period_weight':n['window_user_cycle_weight'],'leaf_top5_disjoint':leaves,
'journal_snapshot':dict(portion(journal),observed_string_string_tree_erase=portion(wal_tree),container='AtomicJournal.h:79-86 values is detached std::map<std::string,std::string>; private m_writes is admitted mutation vector; predecessor/identity are weak, not a strong history chain.'),
'authority_snapshot':dict(portion(authority),observed_room_route_tree_erase=portion(route_tree),container='LobbyAuthority.h:127-153 owns shared DomainBacking, RoomDirectory, roomImages map<RoomIdentity,shared_ptr<const RuntimeImage>>; representative disposal chain releases Directory map<RoomIdentity,shared_ptr<const RoomRouteRecord>>.'),
'batch':dict(portion(batch),journal_dispose_nested=portion([x for x in journal if x in batch]),container='LobbyAuthority.cpp:1099-1112 Batch.predecessor is strong shared_ptr<const AtomicJournal::Snapshot>, expectedWrites vector plus snapshot/candidate/jobs/replies. Owner ACK lambda captures shared Batch.'),
'last_release_chain':['AtomicJournal.cpp:680 owner post captures std::function completion, which captures Authority Batch.','Authority.cpp:2624 ACK lambda finishes; Asio executor_op do_complete destroys handler local after invocation.','The completion function manager destruction releases Batch; Batch.predecessor last strong release destroys the old Journal Snapshot values tree. Sample confirms exact nested _M_manager -> Batch::_M_dispose -> JournalSnapshot::_M_dispose -> string/string tree::_M_erase.','Distinct Authority Snapshot last release during snapshot replacement may dispose RoomDirectory/roomImages; source/8samples is separate from75Journal samples.'],
'potential_change_boundary_not_implemented':['First targeted design question is bounded reclamation/ownership of detached Journal Snapshot and ACK Batch, keeping predecessor/whole-write+namespace proofs alive through ACK. Merely resetting a pointer earlier on the same owner changes accounting position, not CPU cost.','A bounded off-owner reclamation path must preserve last-reader lifetime, count+bytes credits and physical shutdown; moving only Batch.predecessor does not guarantee other old snapshot readers cannot become last releasers.','Persistent/COW Journal values would change shared storage representation and proof/recovery seams. This is a wider separately authorized design, not an inference that verifiesTransition scans retained values.'],
'limits':['75Journal disposal samples are contained within80Batch disposal samples; no summation.','Unknown/low-address in27of362stacks; 360project and319main-rooted do not imply all frames valid.','User-cycle rank only, no conversion to historical1778ms, kernelCPU or full throughput explanation.','DomainBacking disposal0samples does not prove0cost; Release inline/limited sampling applies.']}
(p/'snapshot-lifetime-facts.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps({'leaf_top5':leaves,'journal':result['journal_snapshot'],'authority':result['authority_snapshot'],'batch':result['batch'],'file_sha':hashlib.sha256((p/'snapshot-lifetime-facts.json').read_bytes()).hexdigest()},indent=2))
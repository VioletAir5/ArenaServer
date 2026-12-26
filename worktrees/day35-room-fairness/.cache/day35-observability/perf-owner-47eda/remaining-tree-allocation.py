from pathlib import Path
import re,json,collections,hashlib,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=root/'.cache/day35-observability/perf-owner-47eda/sample-20261105-205900';e=json.loads((p/'evidence.json').read_text())
sha=lambda x:hashlib.sha256(Path(x).read_bytes()).hexdigest();before={f:sha(p/f) for f in ['perf.data','evidence.json','partial-analysis.json','perf-script.partial.log']}
h=re.compile(r'^(.*?)\s+(\d+)\s+(\d+)\.(\d+):\s+(\d+)\s+(\S+):\s*$');f=re.compile(r'\s*([0-9a-f]+)\s+(.*)\s+\((.*)\)\s*$');rows=[];s=None
for line in (p/'perf-script.partial.log').read_text().splitlines():
 m=h.match(line)
 if m:
  if s:rows.append(s)
  s={'ns':int(m[3])*10**9+int(m[4].ljust(9,'0')[:9]),'weight':int(m[5]),'frames':[]}
 elif s and line.startswith('\t'):
  m=f.match(line)
  if m:s['frames'].append(m[2])
if s:rows.append(s)
rows=[r for r in rows if e['derived_window']['start_ns']<=r['ns']<=e['derived_window']['end_ns']];assert len(rows)==362;total=sum(r['weight'] for r in rows)
normal=lambda s:re.sub(r'\+0x[0-9a-fA-F]+$','',s)
def portion(group):return {'raw_samples':len(group),'user_cycle_period_weight':sum(r['weight'] for r in group),'percent_total_window':100*sum(r['weight'] for r in group)/total}
result={'scope':'Same original47eda record and script only; perf-15 original ToolGap remains. Nearest direct project-frame partitions are disjoint within each leaf; no parent/child addition.','window_samples':362,'window_cycle_weight':total,'original_files_sha':before,'leaf_groups':[]}
for leaf in ['std::_Rb_tree_increment(std::_Rb_tree_node_base*)','_int_malloc']:
 hit=[r for r in rows if normal(r['frames'][0])==leaf];blocked=[r for r in hit if any('_M_dispose' in x and ('AtomicJournal::Snapshot' in x or 'LobbyAuthority::State::Batch' in x) for x in r['frames'])];clean=[r for r in hit if r not in blocked];groups=collections.defaultdict(list)
 for r in clean:
  nearest=next((x for x in r['frames'][1:] if x.startswith(('service::','arena::'))),'[no direct project frame]');groups[normal(nearest)].append(r)
 parents=[]
 for nearest,g in sorted(groups.items(),key=lambda kv:-sum(r['weight'] for r in kv[1])):
  ancestry=collections.Counter()
  for r in g:
   names=[normal(x).replace('(anonymous namespace)','anon').split('(')[0] for x in r['frames'] if x.startswith(('service::lobby::LobbyAuthority::State::','service::room::RoomWorker::State::','service::lobby::RoomCoordinator::State::'))]
   ancestry[' -> '.join(names)]+=1
  parents.append(dict(portion(g),nearest_direct_project_frame=nearest,owner_ancestry_raw_counts=dict(ancestry),example_ns=g[0]['ns'],example_frames=g[0]['frames'][:10]))
 assert sum(x['raw_samples'] for x in parents)==len(clean)
 result['leaf_groups'].append(dict(portion(hit),leaf=leaf,excluded_dispose_overlap=portion(blocked),parents=parents))
result['work_view_location']={'sampled_elf':str(root/'.cache/authority-wake-release/wake-47eda331/helper'),'elf_sha':sha(root/'.cache/authority-wake-release/wake-47eda331/helper'),'schedulingWork_base_hex':'0x48c4a0','observed_parent_offset':'0x16e4','call_instruction_hex':'0x48db80','inspection':'objdump read around sampled offset: checks receipt.applied at node+0x70, compares expiresAt at node+0x68 to now/nextReceipt, invokes _Rb_tree_increment then repeats. This is the inner receipts expiry aggregation, not outer roomImages traversal.','source':'47eda331:services/lobby/src/RoomCoordinator.cpp:582-590','invalidation':'523 requires same Authority snapshot.revision as whole WorkView; changed ACK revision rebuilds all receipt aggregation. Health/runtime/clock/receipt-expiry invariants still apply.'}
result['source_anchors']={'registry_pure_validation':'47eda331:services/lobby/src/OnlineRegistry.cpp:51, shared validator builds uniqueness indexes; malloc4:3 via validateFrozen/full freeze,1 via working restore precheck.','registry_restore':'47eda331:services/lobby/src/OnlineRegistry.cpp:625, rebuild mutable Entry/room indexes;3 malloc samples via working/full transactions.','metadata':'47eda331:services/lobby/src/LobbyAuthority.cpp:103 and310-335, cross-index room/player/transport sets;3malloc:2full freeze,1freezeRooms.','migration_plan':'47eda331:services/lobby/src/RoomMigration.cpp:805, copies RoomDirectory map nodes while sharing immutable route records;4malloc:2full,2room-only.','co_proposal_increment':'47eda331:services/lobby/src/RoomCoordinator.cpp:768-802 applyBudget scans before.receipts, observed2tree-increment samples under proposal.','authority_cutoffs':'47eda331:services/lobby/src/LobbyAuthority.cpp:appendRoomCutoffs,2malloc;not a dispose stack.','authority_writes':'47eda331:services/lobby/src/LobbyAuthority.cpp:2615 expectedWrites=mutations,2malloc under admit vector copy.','core_encode':'47eda331:services/lobby/src/AuthorityCodec.cpp encodeCoreCheckpoint,1nearest encode +1generated SessionBinding allocation (2distinct samples).'}
result['summary']='Tree increment is concentrated in Co WorkView receipt expiry scanning (27of34,7.539%all-window cycles). malloc31 is dispersed; no nearest direct project caller exceeds4samples. Neither leaf overlaps Batch/Journal dispose in this window. No claim one optimization solves all pipeline capacity.'
result['limits']=['Original record-15/partial evidence remains unchanged. No new native process/profile/source edit.','Nearest direct frame may be absent/inlined;1tree sample only typed Authority ACK manager,1malloc belongs fdCount/Harness.sample despite no direct namespace prefix.','User cycles only, small subgroup counts and imperfect unwind; not exact elapsedCPU/kernel contribution.','Current root edits sharedJournal; all source anchors read via git show47eda to avoid attributing candidate code to old samples.']
assert all(sha(p/f)==v for f,v in before.items())
(p/'remaining-tree-allocation-facts.json').write_text(json.dumps(result,indent=2)+'\n')
print('OUTPUT_SHA',sha(p/'remaining-tree-allocation-facts.json'));print('LEAVES',[(x['leaf'],x['raw_samples'],x['excluded_dispose_overlap']['raw_samples']) for x in result['leaf_groups']])
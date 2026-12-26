from pathlib import Path
import json,hashlib,subprocess,statistics
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/typed-path-readonly'
frames=json.loads((out/'wal-path-frames.json').read_text())
selected=[f for f in frames if 704<f['revision']<=871]
apply=[f['logical_advances'] for f in selected if f['logical_advances']]
typed=[f['logical_advances'] for f in selected if f['logical_advances'] and f['kind']=='room_namespace_only']
paths=['services/lobby/src/LobbyAuthority.cpp','services/lobby/src/RoomCoordinator.cpp',
'services/lobby/src/RoomMigration.cpp','shared/src/persistence/AtomicJournal.cpp']
data={
'status':'READONLY source/previous evidence/closed WAL audit only; no source mutation, native, instrumentation, profiling or new benchmark',
'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),
'source_SHA256':{p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in paths},
'input_run':str(root/'.cache/release66-diagnostic/release66-20261106-005457'),
'evidence':{'expected_offered_opportunities':40000,'capture_applied':1847,'missing':38153,
'capture_rev':871,'baseline_rev':704,'rooms':1000,'advanced_histogram':{'1':153,'2':847},
'capture_canonical_tick_inbox':961,'final_canonical_tick_inbox':991,
'close_logical_total_NOT_capture':4383,'epochs_changes':0,'handoffs':0,
'raw_clock':'stable in actual run; no clock replacement; maxRT/MONO step45591ns',
'physical_closed':True,'fd_return':'4->4','threads_return':'1->1'},
'typed_proof':{'measurement_frames':167,'full_core_meta_frames':41,'room_namespace_only_frames':126,
'typed_apply_count':sum(typed),'typed_apply_frames':len(typed),'full_apply_count':1847-sum(typed),
'full_apply_frames':2,'all_apply_frames':len(apply),'mean_apply_batch':statistics.mean(apply),
'median_apply_batch':statistics.median(apply),'max_apply_batch':max(apply),
'typed_apply_mean':statistics.mean(typed),'core_plus_meta_bytes':5425284,'all_frame_bytes':8026713,
'all_331_encoded_core_states':'distributed=true; actors=matches=queued=queueEntries=0',
'interpretation':'Pinned source only omits Core/meta on freezeRooms branch (nonempty namespace mutations); this branch makeSnapshot(source.m_domain) shares exact immutable DomainBacking. Full Core/meta bytes are actual IO sizes, not CPU percentages.'},
'call_chain':[
['helper:82-102','pending_rooms real create ACK, then online.installVerified/joinRoom; no Work.legacyRooms actor creation'],
['RoomCoordinator.cpp:1299-1311','warm installed worker -> execute'],
['RoomCoordinator.cpp:1496-1523','nonmanaged advancing tick without release/retire -> localApply build when within actual authority roomBudgetLimits'],
['RoomCoordinator.cpp:589-699','FIFO same-room/generic/isolated/cost/bytes barriers; submitRooms for build; one writing WAL loan'],
['LobbyAuthority.cpp:3859-3899','typed builder admitted to controlJobs; Stats.roomPending0 is expected, not typed bypass'],
['LobbyAuthority.cpp:2757-2775','all builders plus canUseRoomOnly -> no WorkingState restoration'],
['LobbyAuthority.cpp:1228-1258,2900-2913','migration.plan + shared exact m_domain + projectImages/validMetadata; only namespace WAL mutations'],
['LobbyAuthority.cpp:2578-2624','physical WAL ACK + whole transition/CAS and directory publish precede immutable snapshot publication']],
'maintenance_gate':{
'anchors':['signalRound1604','canUseRoomOnly1185','tickWork1788','transact2722,2853','advance2106','encode2507'],
'facts':'Every manual pulse increments maintenanceRequested. Nonempty roomImages makes tickWork true even empty queue. UnACK maintenance conservatively blocks roomOnly; advance calls queue.advance(now), preserving lastNow. ACKed continuations/builders can share domain again.',
'not_proven':'WAL does not reconstruct instantaneous maintenanceRequested/Committed; two full Apply frames match pending maintenance but exact rejection reason needs branch counter. Full frames must not be optimized away merely because queue empty.'},
'co16_gate':{
'anchors':['RoomCoordinator.h:45-48','RoomCoordinator.cpp:543,589-624,637-664,1721-1761,439-445'],
'facts':'helper maxInflight16; Data cap32, Control16; action cap32; maxBatch128 unchanged. running retains data job until canonical action completion/done, not only RPC response. batch additionally bounded by ready independent actions/FIFO/bytes and one WAL loan.',
'caveat':'Production Service uses Co128/maxBatch64 per Root independent audit. Worker owns single-variable16->128 diagnostic; do not compare this helper as Service acceptance.'},
'hypotheses':[
{'id':'H1','claim':'Mandatory full maintenance turns consume significant owner time/IO amid typed applies.',
'actual_support':'41full frames and5.425MB Core/meta in2s; all Registry1000; no legacyactors or queued tickets.',
'falsifier':'Fixed phase aggregate actualfull CPU/time share small; WAL physical wait or another stage dominates.',
'minimum_future_observation':'owner fixed enum reason mask for roomOnly eligibility plus full/roomOnly turns; aggregate duration working/advance/freeze/encode/admit-toACK separately; no per-room/log IO; after explicit Root approval only.'},
{'id':'H2','claim':'Co16 retained physical loan window + ready completion pattern keeps canonical batches small.',
'actual_support':'Apply median16 max25, 120typed batches avg15.2, Data cap32 and one writing.',
'falsifier':'Co128 singlevariable leaves batch distribution and throughput similar; then not dominant window limit.',
'minimum_future_observation':'worker existing Co128 run + same offline WAL batch distribution, no duplicate workload or source observer needed.'},
{'id':'H3','claim':'Remaining per-candidate1000-room work and serial WAL service still dominate even on typed path.',
'actual_support':'canUseRoomOnly scans registry/transports; migration.plan; projectImages rebuilds map; validMetadata reconstructs entry/set indexes; Co.schedule scans1000 and worker/nodes/receipt/eligible loops.',
'falsifier':'actual sameRelease phase timing shows these negligible vs RPC/physicalwriter latency.',
'minimum_future_observation':'one minimal fixed stage sum/count/max observer for Co.pass and roomOnly plan/project/metadata/admit/physicalACK, never alter deadlines or count polled snapshots asACKP99.'}],
'complexity_boundary':'Manual images return at validMetadata200 before managed allocation find_if205. This fixture supports O(NlogN) map/set rebuild + allocations/scans, not a managed O(N²) attribution.',
'semantics_and_limits':[
'40000 denominator remains unmet. Manual requestTick has boolean coalescing and pendingTick satisfies repeated pulse;38153 missing manual offered opportunities are NOT all proven durable automatic ordinal debt. Do not rename this as formal20Hz due cohort.',
'961tick inbox at capture (5335admitted-4374applied) and991 afterclose (5374admitted-4383applied) persist while physicalloans0. Physical close does not erase logicalwork or allow late4383 to replace1847capture.',
'No current sameRelease phase timing/profile exists; no hotspot percentage or bottleneck dominance claim.',
'0Authorityreject/2Co reject/stableclock/0epochchurn refutes earlier massive reject/clock-churn explanation for this run, not every possible RPC latency issue.',
'No cache observer candidate applied or executed; no gate/timeout/queue/TTL/replay bound changed.'],
}
(out/'source-path-findings.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'path':str(out/'source-path-findings.json'),'head':data['head'],'typedApply':sum(typed),'totalCaptureApply':1847,'native_or_source_changes':False},indent=2))

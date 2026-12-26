from pathlib import Path
import json,math
base=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-worker');model=json.loads((base/'replay-size-models.json').read_text());one=model['models'][0];payload=one['payload_bytes'];parts=32;overhead_per_part=10;outer=12;value=parts*(payload+overhead_per_part)+outer;key=one['key_bytes'];charge=key+value+128
proposal={
 'stage':'READ ONLY concrete minimal proposal; not implemented, built or performance validated',
 'head':'69a3d2551a4b113aab8e0ccb17707f8c6acd4e89',
 'scope':'finite complete70s normal-room history with opaque exact replay parts; no history deletion, tick dropping, shortened run or room freezing',
 'schema':{
  'file':'services/lobby/proto/lobby_state.proto',
  'new_message':'message DirectoryReplayPart { uint64 first_tick=1; uint64 last_tick=2; bytes payload=3; }',
  'existing_message_extension':'DirectoryReplay retains existing fields1..6; add repeated DirectoryReplayPart parts=7;',
  'versions':{'v2_singleton':'existing version2 has nonempty payload6, parts7 empty; retain unchanged reading and exact payload bytes','v3_container':'version3 requires payload6 empty and1..32parts, wrapper first_tick==parts.front.first_tick and last_tick==parts.back.last_tick; no mixed representation','legacy_v1':'existing replay/ namespace and AuthorityCodec v1 segments untouched; Directory initialTick may be nonzero after legacy adoption'},
  'capacity':'sum(parts[i].payload.size())<=RoomDirectoryLimits.maxReplayBytes; each part nonempty, part metadata/range checked, aggregate serialization still<=wireLimit4MiB. maxReplayBytes remains an opaque-payload budget, preserving exact-cap singleton semantics;32part metadata worst<2KiB. Do not silently redefine this into stricter total-envelope bytes for oldv2 values.'},
 'keys_and_index':{
  'key':'unchanged room-directory/replay/<room>/<incarnation>/<firstTickOfContainer>',
  'tail_index':'private ephemeral map<RoomIdentity,uint64_t firstTick>, one entry per retained lifetime; built by numeric span validation atload and copied into next Candidate. No persisted extra routing field or per-tick key lookup scan.',
  'append':'RoomApply replay remains original singleton/range opaque bytes. Append as a new part to current tail if partCount<32 and raw aggregate byte bound holds; otherwise stage newv3 key beginning atincoming firstTick. Wrapper aggregate first/last updated. Never decode/merge/reencode the inner ReplayLog in RoomMigration.',
  'v2_tail':'optional minimal promotion: wrap oldv2 first/last/payload as exact part0 only when appending a new part, retaining identical raw bytes; all earlier v2 records remain unchanged. Or seal v2 and begin a newv3 key; choose one deterministic policy, tests must pin it.',
  'layering':'RoomMigration owns only container identity/range/budget; ReplayArchive/RoomWire retain inner semantic decoding. No RoomActor/kernel call is introduced into Lobby planning.'},
 'same_batch_and_idempotence':{
  'read_view':'lookup writes.find(key) first, including explicit deletion/nullopt, otherwise base.m_durable->values; tail selection always from next/Candidate index updated by earlier commands, not only base.',
  'stage_write':'insert_or_assign one final encoded value per key; multiple same-room RoomApply in onebatch append to the staged container. Replay key count increments once for genuinely new keys, not once per appended part.',
  'lost_ack_same_image':'find current candidate tail using candidate index and layered write view; locate part by EXACT first_tick+last_tick; require part.payload==c.replay.bytes. Compare original opaque bytes, not a hash or decoded semantic equivalence. Version2 normalizes to one part view for this check.',
  'different_image':'retain all original owner/epoch/lifecycle/inbox/cursor/tick checks. Contiguity incoming first==previous physical tick+1 and last==new image.tick unchanged.',
  'proof':'AtomicJournal exact mutation namespace proof/publish CAS unchanged; no manually fabricated Snapshot revisions or discarded old payload.'},
 'load_validation':[
  'Reject unsupported version, unknown fields, noncanonical encoding, empty/mixed payload+parts,0or>32parts, zero first, last<first, overflow, wrong key identity/first.',
  'Within v3 require strictly contiguous part ranges using checked last+1; wrapper range exactly covers allparts; charge opaque byte SUM with overflow checks before copying.',
  'Count stored replay containers against existing65536 cap. For each room sort container spans numerically; first must be room.initialTick+1, every next contiguous, finalend==room.image.tick, all spans belong to retained exactRoomIdentity. Build tail index from this validated order.',
  'Legacy initialTick>0 remains legal; complete legacy prefix continuation is validated by ReplayArchive as before, not forced to start directory ticks at1.'
 ],
 'archive_reader':{
  'expand':'Keep sorted storage-container keys (<=65536), then iterate bounded parts in-place. Feed each raw part into existing directory RoomWire.decodeReplayLog path and current physics/structural template checks. Do not flatten all1.4Mparts into a separate vector.',
  'continuity':'Each inner payload must match part first/last; preserve full checkpoint/config continuity, every physical tick, original member roster and all ordered accepted/rejected input attempts and checksum. FullRoomActor replay still locates desync absolute tick.',
  'bounds':'directoryExtents counter counts storage containers; expanded parts bound is checked maxRecords*32 separately from maxTicks. maxRecords still bounds complete source map. totalTicks<=explicit aggregate limit, no skipped parts.',
  'v1_v2':'Existing legacy v1 and directoryv2 readers remain; mixed old-prefix/new-tail histories reassemble in exact time order with no gap/overlap.'},
 'cli_and_service_capacity':{
  'service':'explicit journal maxStateBytes=256MiB for this finite scenario; maxKeys=65536 remains because44kcontainers+~1003other keys fit. Default32MiB must not silently open a larger service state on export.',
  'cli_arguments':'add explicit bounded --journal-max-state-bytes (hard256MiB), --journal-max-keys (hard1M), --max-total-ticks2000000, --max-total-bytes e.g256MiB; parser reject zero/overflow/overhard cap before opening.',
  'application':'apply journal values to Store::Config before constructor recovery, and explicit aggregate tick/byte values to assembleReplayArchives. Keep per-file64MiB default for each~1400tick room file, either separate aggregate limits or document current reused-limit behavior precisely.',
  'current_default_failures':'current exporter defaults65536keys/32MiB Store then1M aggregate ticks/64MiB aggregate output;1.4Mticks and78.5MB one-member output need explicit override.',
  'durability_note':'No pruning in this candidate, so existing WAL fdatasync remains canonical. Existing ReplayWriter.finish onlyfstream.flush/close and Recorder append bool is queue admission; neither authorizes historical WAL deletion.'},
 'finite70s_size_estimate':{
  'basis':'offline actual 1member0input wire values with steady tick1001; analytical encoded-size estimate, NOT measured RSS/live performance',
  'single_payload_bytes':payload,'per_part_wire_overhead':overhead_per_part,'container_value_bytes_for32fullparts':value,'representative_key_bytes':key,'journal_charge_lower_bound_per_full_container':charge,
  'sixty_seconds':{'ticks':1200000,'keys':38000,'replay_charge_upper_rounded_full_tail_estimate':38000*charge},
  'seventy_seconds':{'ticks':1400000,'keys':44000,'replay_charge_upper_rounded_full_tail_estimate':44000*charge},
  'other_state':'add actual serialized1000directory routes/receipts+core/meta. At normal20Hz and default10s receipt retention, roughly200tick receipts per room; use actual bytes/capacity, do not pretend replay bytes equal totalstate.',
  'working_budget':'~141.4MB replay + estimated20..30MB routes/receipts + registry/meta + hot admitted inputs + string capacity headroom.256MiB configured live state is plausible for measured1member/noinput normal fixture,128MiB is not. It is not a bound for arbitrary64members/256inputs per tick; measure exact state charge before admitting such work.',
  'lifetime_limit':'32part containers postpone65536key ceiling to~103s at20k physical ticks/s, excluding other keys; this is finite70s capacity, not indefinite history scalability.'},
 'performance_risks':[
  'Opaque packing repeats each singleton initial checkpoint/config; unlike semantic ReplayLog merging it does not compress those bytes. Correct layering is preserved, but retained byte cost remains~100B/tick plus part metadata.',
  'Append rewrites bounded tail; for32equal parts, sum(1..32)/32=16.5x replay-only write bytes versus immutable singleton keys. Finite maximum does not imply low P99.',
  'AtomicJournal still deep-copies the whole map+strings every batch and apply rescans it; atS=180MB,C=300commits/s, illustrative copied bytes54GB/s (NOT measured). Compaction transient frames/result plus old/new states can approach several times S; external snapshot readers may pin more.',
  'This addresses capacity gates; cannot claim10ms ticklag from it. Need isolated formal workload to measure copyCPU, fdatasync/compaction, actual state charge and RSS/loan peaks.'
 ],
 'tests_required':[
  'v2only and legacyv1+v2+v3 recovery/export; legacy initialTick>0; no history shortening.',
  '1/31/32/33parts rollover; byte budget rollover before32; exact-cap singleton; oversizedpart/overflow reject with no partial mutation.',
  'Multiple same-room Apply in onebatch, tail rollover in samebatch, lost ACK before/aftercontainer append and afterrollover; EXACT opaque payload mismatch rejects, even semantically equal decode/hash substitutes.',
  'Malformed version/mixed fields/empty/gapped/overlapping/wrongkey/wronglast/crossincarnation/rawsum overflow corruptions failclosed.',
  'Real WAL CAS proof, lost sync ACK, compaction/reopen, migration both directions/restart preserve every tick and input; no fake snapshots.',
  'Full70s1000normal*20Hz history (plushot), all1.4M physical records present and replay checksums equal; latest image/session bindings unchanged; expiredgrace still correct.',
  'Explicit CLI2000000 aggregate ticks and state256MiB succeeds; defaults/zero/overflow/unsupported budgets fail clearly; tamperedpart reports exact tick.',
  'Run normal/ASan/TSan focused invariants, then isolated fullDay35 performance/faultgate. Report actual perpart/container bytes, state capacity, peakcopies/RSS, compaction and rejection accounting.'
 ]}
(base/'opaque-replay-container-proposal.json').write_text(json.dumps(proposal,ensure_ascii=False,indent=2)+'\n');print(json.dumps({'path':str(base/'opaque-replay-container-proposal.json'),'container_value32':value,'charge32':charge,'replay60s':38000*charge,'replay70s':44000*charge,'not_implemented':True},indent=2))
from pathlib import Path
import hashlib,json,subprocess,re
root=Path(__file__).resolve().parents[2]
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
checkpoint=json.loads((root.parent/'day35-replay-archive/.cache/archive-manifest/checkpoint-result.json').read_text())
assert all(sha(root/p)==v for p,v in checkpoint['source_sha'].items())
assert subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True)==''
changed=subprocess.check_output(['git','diff','--name-only',checkpoint['commit'],'HEAD'],cwd=root,text=True).splitlines()
assert set(changed)=={'services/lobby/src/LobbyAuthority.cpp','services/lobby/src/RoomCoordinator.cpp'}
source=(root/'tests/lobby/ReplayArchiveTest.cpp').read_text();tests=re.findall(r'TEST_F\(\s*(\w+)\s*,\s*(\w+)\s*\)',source);groups={}
for fixture,name in tests:groups[fixture]=groups.get(fixture,0)+1
plan={
 'stage':'Design/API preparation; no configure/build/test, no production changes yet',
 'branch':subprocess.check_output(['git','branch','--show-current'],cwd=root,text=True).strip(),
 'base':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),
 'checkpoint_11_blobs_match':checkpoint['source_sha'],'integration_delta_only':changed,
 'owned_source_scope':['services/lobby/include/lobby/ReplayArchive.h','services/lobby/src/ReplayArchive.cpp','services/lobby/include/lobby/ReplayArchiveView.h (new)','services/lobby/src/ReplayArchiveView.cpp (new)','services/lobby/src/ReplayArchiveDetail.h (new private common typed accumulator, if needed)','services/lobby/tools/ReplayExport.cpp','tests/lobby/ReplayArchiveViewTest.cpp (new)','services/lobby/CMakeLists.txt','tests/lobby/CMakeLists.txt'],
 'public_interface':{
  'ReplayArchiveView':'Private factory; immutable copied exact canonical head KVs, compact pack/group metadata, selected group mask and topological pack order. matches(snapshot) compares exact whole head KV set, excludes global revision; no raw records retained.',
  'ReplayArchiveViewReader':'One concrete borrowed Store reader, no owned file/thread. validate(snapshot&, completion<View>), inspect(snapshotPtr, viewPtr, ReadBudget, completion<Tails>), assemble(... completion<Archives>); admission expected<void,ErrorCode>, one active job, stop/stats.',
  'origin':'View carries private per-reader read-capability identity, usable only with that Reader borrowing the current Store. New Reader/reopened Store revalidates; external View alone owns only immutable metadata.',
  'completion':'Rejected admissions never callback. Accepted work completes exactly once; IO work completes on Store callback strand, no-IO/empty cases may complete inline. State/Job are captured, never the wrapper. User completion exceptions isolated.',
  'stop_close':'stop fences new jobs and marks current job cancelled, but accepted Store read is never abandoned. Callback returns Cancelled only after actual read delivery, then clears retained private payload and ends reader loan. Reader.closed requires stop+no active op/user callback. Caller retains Store until Reader closed and Store stopped/closed; Store callback tail/physical credits remain Store-owned. Reader destructor requests stop and owns no joinable thread.',
  'reentrancy':'One active operation covers its final completion. Store may briefly hold completed delivery plus next sequential read (at most two); Store capacity rejection is propagated explicitly, never bypassed. Recommend maxPending>=2/read credit>=8MiB for the Store used by this offline/startup reader.'
 },
 'validation':[
  'Copy bounded canonical head KVs and decoded head metadata synchronously; do not retain a whole hot Snapshot during long file validation. Head raw wire <=512B, count <=maxHeads, strict version/canonical fields/digest/group/range/count arithmetic.',
  'Walk each canonical head backwards: actual Store.read verifies each unique content-addressed pack once. Per selected group check identity, last==expected through, consecutive singleton DirectoryReplay v2 exact original keys, original KV byte sum/count, previous reference and terminal initialTick. Missing/corrupt/truncated/wronggroup fails.',
  'Memo one bounded metadata entry per unique pack and its <=64 group descriptions; no raw value/key vectors copied. Cached group validation flags are applied only when group is canonical-reachable; unselected groups never add canonical counts, history, physics or output.',
  'Track visited group references and dependency graph for selected refs only; bound unique packs/group refs/metadata capacities/raw source counts/bytes independently; reject cycles/gaps. Never intern unreachable previous chains.',
  'Seal immutable View after all head cumulative source bytes/counts agree with selected chain. View matching does not imply current tail/anchor validity; every inspect/assemble fully rescans the supplied immutable current Snapshot and checks live tail/anchor.'
 ],
 'consumption':[
  'Two passes bound memory: first validates/memoizes pack metadata, second reads each unique pack once in selected dependency topological order. At most 2P file reads for validate+one consume, not 64P for shared packs.',
  'Reuse one ReplayArchiveAccumulator<Physics> implementation for old synchronous and new async paths: legacy v1 prefix, archived DirectoryReplay v2 prefix, live DirectoryReplay tail. Per identity maintain config/checkpoint/tick/checksum AND legacy-to-directory flag. No global directoryHistory bool during interleaved pack traversal.',
  'Process only selected groups from each pack; retain at most one Store pack plus bounded inner decoded segment and existing output accumulator. Do not flatten 1.4M raw singleton records or retain every Pack.',
  'Structural template remains unable to call RoomActor; physics template validates every tick/checksum and full checkpoint fields, preserving absolute desync tick.',
  'Existing reserve(size+oneSingleton) can cause quadratic tick relocation; shared accumulator must use one known final room reservation or bounded amortized growth, while prechecking budgets.'
 ],
 'budgets':{
  'view_defaults':{'maxHeads':4096,'maxUniquePacks':4096,'maxGroups':262144,'maxCanonicalSourceRecords':2000000,'maxCanonicalSourceBytes':1073741824,'maxMetadataBytes':67108864},
  'physical':'Actual metadata capacities charged; Store independently accounts <=4MiB/read through delivery, at most two transient read loans. External completed View/result retention requires caller budget.',
  'source_snapshot':'maxRecords separately limits live canonical Snapshot keys (<=1000000), not archived source records; retain existing codec/node/per-segment limits.',
  'output':'New ReadBudget separates ReplayFileLimits (per-file64MiB, per-file maxTicks1M) from maxTotalTicks/maxTotalBytes. Old sync wrappers preserve their existing strict aggregate interpretation. CLI defaults stay strict and explicit --max-total-ticks2000000 --max-total-bytes268435456 enables target.',
  'rss':'256MiB is encoded output budget, not an RSS claim; bounded decoded ReplayLog/vector capacities add memory. No Day35 P99/RSS success implied.'
 },
 'cli':{
  'args':['--state-dir','--output-dir','--archive-dir required when heads exist','--max-state-bytes','--max-keys','--max-total-ticks','--max-total-bytes','--max-file-bytes','--max-file-ticks','--archive-max-bytes','--archive-max-files','--view-max-packs','--view-max-groups','--view-max-source-records','--view-max-source-bytes','--view-max-metadata-bytes'],
  'finite_target_example':'--max-state-bytes67108864 --max-keys1000000 --max-total-ticks2000000 --max-total-bytes268435456 --max-file-bytes67108864 --max-file-ticks1000000 --archive-max-bytes1073741824 --archive-max-files4096',
  'flow':'Acquire actual journal offline lock, detect heads, require existing nonsymlink archive-dir, construct actual Store/read capability, validate View, physics assemble, use existing per-file writer with explicit per-file limits. Stop/drain Reader then Store and journal before destruction. No default Authority/startup/controller hookup.',
  'compatibility':'Old no-head API/CLI path remains available. Old snapshot-only APIs still reject archive heads; preserve old exact error strings needed by Stage2 test while adding a clear new Reader/CLI missing-view error.'
 },
 'tests':[
  'Actual RoomRuntime ordered inputs -> real WAL -> Store packs -> manifest CAS -> View -> pre/post assembled logs and exported .arena bytes/checksums identical.',
  '64-room shared pack only one read per pass; subset canonical groups excludes unpublished bad inner payload and does not create phantom history; multichain/shared previous packs.',
  'initialTick>0 requires real legacy v1 history to the anchor before archived v2+tail; missing legacy remains failclosed, no invented tick zero.',
  'missing/corrupt/truncated files, wrong reference/group/identity, gaps, sourceBytes/count mismatch; exact head set mismatch/added/removed, unrelated revision advance succeeds.',
  'unique pack/group/metadata/source limits independent of snapshot maxRecords and aggregate output; per-file and aggregate byte/tick tests separate.',
  'stop while actual pread barrier is held keeps physical loans; RAII release then exactly one Cancelled/completion, real FD/thread/lock drain; no production sleep hook.',
  'actual CLI subprocess pre/post bytes, missing --archive-dir, explicit budget/invalid/repeated args, locked journal/archive, no overwrite.',
  'Valid SHA content-addressed self-reference cycles cannot be manufactured honestly without a hash fixed point; graph helper can test cycle metadata directly, real Store tests assert corrupted/self-looking references fail closed before a View is issued.'
 ],
 'existing_replay_source_fixture_counts':groups,
 'regression_note':'Prior70 selected ReplayArchiveTest(8) only. This lane changes directory replay consumption, so additionally include every DirectoryReplayArchiveTest from same binary, not just the eight legacy fixture cases.',
 'no_edits':'No Authority/Coordinator/AtomicJournal/Store implementation change; no default archival/startup enablement; no commit before acceptance.'
}
(root/'.cache/archive-view/plan.json').write_text(json.dumps(plan,indent=2));print(json.dumps({'plan':str(root/'.cache/archive-view/plan.json'),'base':plan['base'],'blobs_match':11,'delta':changed,'existing_replay_fixtures':groups},indent=2))
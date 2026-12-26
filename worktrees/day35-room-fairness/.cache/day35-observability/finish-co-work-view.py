from pathlib import Path
import hashlib,json,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/co-work-view'
co=root/'services/lobby/src/RoomCoordinator.cpp'
test=root/'tests/lobby/RoomCoordinatorTest.cpp'
s=co.read_text()
replacements=[
('''        std::string node;
        std::optional<std::string> worker;
        bool unknown{false};''','''        /// Ready discovery node in its original configured order.
        std::string node;
        /// Exact positive-probe process identity, when qualified.
        std::optional<std::string> worker;
        /// Ready node awaiting a probe for the current runtime version.
        bool unknown{false};'''),
('''        std::uint64_t version{0};
        std::vector<QualifiedNode> nodes;''','''        /// Runtime snapshot version shared by every ready-node row.
        std::uint64_t version{0};
        /// Probe qualification captured once on this owner pass.
        std::vector<QualifiedNode> nodes;'''),
('''        RoomIdentity room;
        WorkKind kind;
        std::string target;''','''        /// Exact room lifetime, without borrowing its directory record.
        RoomIdentity room;
        /// Existing per-route scheduling priority.
        WorkKind kind;
        /// Owned replacement worker only for a recovery action.
        std::string target;'''),
('''        std::uint64_t revision{0};
        QualifiedWorkers qualified;
        Clock::time_point builtAt;
        std::optional<std::int64_t> nextReceipt;
        std::vector<WorkItem> items;''','''        /// Coherent Authority snapshot used to classify the work.
        std::uint64_t revision{0};
        /// Discovery and health facts determining owner qualification.
        QualifiedWorkers qualified;
        /// Lower time bound; clock rollback requires reclassification.
        Clock::time_point builtAt;
        /// Earliest strictly future applied receipt expiry, if any.
        std::optional<std::int64_t> nextReceipt;
        /// Sorted semantic candidates; admission and retry remain live.
        std::vector<WorkItem> items;''')]
for before,after in replacements:
    assert s.count(before)==1,before
    s=s.replace(before,after,1)
co.write_text(s)
formatted=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
'--assume-filename='+str(co)],input=s,text=True,capture_output=True,check=True).stdout
co.write_text(formatted)
original=(out/'original/tests/lobby/RoomCoordinatorTest.cpp').read_text()
start=original.index('TEST(')
actual=test.read_text()
assert actual[actual.index('TEST('):].startswith(original[start:])
private=root/'services/lobby/src/RoomJobIndex.h'
assert hashlib.sha256(private.read_bytes()).hexdigest()=='0c79a6a90d79b5d06202eab88398937a0e10156170e6abdf9dea556edbc8d001'
manifest={'state':'SOURCE WRITTEN / NOT BUILT OR RUN / Root review pending',
'base':'11d8f0d9cf9f3ba35e56ff1a6af9afc8072f3d28',
'files':{str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [co,test]},
'unchanged_privateheader_SHA':hashlib.sha256(private.read_bytes()).hexdigest(),
'old_24_registered_test_bodies_byte_identical':True,
'new_tests':['RoomCoordinator.CachedWorkPrunesReceiptWithoutAnotherAuthorityRevision',
'RoomCoordinator.CachedWorkRefreshesAProbeWithoutAnExternalCommit'],
'cache_key':'captured Authority revision + onepass ready-discovery/version + freshpositiveUUID/negative/unknown table; [builtAt,nextFutureAppliedReceiptExpiry), rollback invalidates',
'physical_boundary':'WorkView has IDs/kind/ownedRecover target; const shared perpass view guards synchronous reentry; no route borrows; original native/canonical/base/inbox/handoff callbacks unchanged',
'installed_cleanup':'directory.controlRevision changes only; no active grant pruning based on the workview',
'fixture_setup':'Only legitimate existing Worker Config.configuredReady defaults true via two fixtureatomics; old24case bodies unchanged, no timeout changes.',
'preparation_tool_gap':'Postwrite static validation initially searched an unformatted single-line TEST macro and failed; corrected to the actual firstTEST span. No compile or productRED observed.',
'no_native':True}
(out/'source-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps(manifest,indent=2))

from pathlib import Path
import hashlib,json,difflib,re,subprocess
root=Path.cwd();out=root/'.cache/day35-fairness/coalesced-pass-proposal';out.mkdir(exist_ok=True)
path=root/'services/lobby/src/RoomCoordinator.cpp';original=path.read_text();expected='167959640931ce4707fd42592458e70aaa87d3023373bea98e14f4d47043d04f'
assert hashlib.sha256(original.encode()).hexdigest()==expected,'Co changed; refuse cache proposal'
candidate=original
# Only completion sites: the first two self->pass() are RPC and Authority-WAL.
assert candidate.count('self->pass();')==3
candidate=candidate.replace('self->pass();','self->requestPass();',2)
marker='    void pass() noexcept\n'
helper=r'''    /** @brief Batches ready completions behind one existing owner wake. */
    void requestPass() noexcept
    {
        if (wakePosted.exchange(true))
            return;
        try
        {
            boost::asio::post(
                strand,
                [self = shared_from_this()]
                {
                    self->wakePosted.store(false);
                    self->pass();
                }
            );
        }
        catch (...)
        {
            wakePosted.store(false);
            // Physical completion already released its loans. Preserve
            // the old owner-local drain if posting cannot allocate.
            if (strand.running_in_this_thread())
                pass();
        }
    }
'''
assert candidate.count(marker)==1;candidate=candidate.replace(marker,helper+marker)
a=candidate.index('void RoomCoordinator::wake() noexcept\n');b=candidate.index('std::expected<RoomCoordinator::Cancellation, Status>',a)
candidate=candidate[:a]+'''void RoomCoordinator::wake() noexcept
{
    const auto state = m_state;
    if (!state->stopping.load())
        state->requestPass();
}
'''+candidate[b:]
(out/'RoomCoordinator.original.cpp').write_text(original)
(out/'RoomCoordinator.candidate.cpp').write_text(candidate)
(out/'candidate.patch').write_text(''.join(difflib.unified_diff(original.splitlines(True),candidate.splitlines(True),fromfile='a/services/lobby/src/RoomCoordinator.cpp',tofile='b/services/lobby/src/RoomCoordinator.cpp')))
tests=(root/'tests/lobby/RoomCoordinatorTest.cpp').read_text()
names=re.findall(r'TEST\(\s*RoomCoordinator\s*,\s*(\w+)\s*\)',tests)
manifest=dict(prepared_head=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),co_analyzed_source_commit='69a3d2551a4b113aab8e0ccb17707f8c6acd4e89',original_sha256=expected,candidate_sha256=hashlib.sha256(candidate.encode()).hexdigest(),production_files_touched_if_applied=['services/lobby/src/RoomCoordinator.cpp'],not_applied=True,not_compiled=True,not_tested=True,
 changes=['RPC physical transport decrement + completion handler finish before requestPass','Authority-WAL result/action completions finish before requestPass','Existing wakePosted atomic is the sole queued-pass flag and still participates in stopped accounting','Public wake reuses requestPass and keeps stopping guard','poll, constructor, admin continuation and stop retain direct full-pass/drain semantics','Owner post allocation failure clears flag and falls back to original synchronous noexcept pass only on owning strand'],
 preserved=['routeAfter round robin','fresh config-version/probe qualification','all control migration/receipt-expiry scans','Data/Control/Hint physical limits','actions batching and writing fence','stop timer cancellation and physical loan lifetimes','all timeouts/liveness policy','WAL and schema'],
 evidence=['current69-native-profile-20261104-203435:Co pass inclusive FP lower-bound31.61%,owner99.37%onecore,not SLO','current69-co-status-20261104-210139:20Applied,Data912 delivered rejects;durable541handoffs448aborts0ownertransfer'],
 focused_regression=names,
 causal_red_plan=dict(seam='Actual native Coordinator callback burst with cache-only pass-request/pass-execution counters; no permanent test hook or mocked scheduler implementation',baseline='RPC/WAL callbacks call full pass synchronously, so each selected completion produces a pass before later already-ready completions drain',candidate='A batch of already-ready completions releases loans/handles results first and a single wakePosted owner task runs the full pass; record counter/event ordering for causality',limitation='Public Stats does not expose pass count; do not call ordinary semantic-suite PASS proof of coalescing performance. Use a cache-only counter observer on both actual baseline and candidate, then restore through normal build.'),
 safety_checks=['Actual allocation-failure probe specifically at requestPass boost::asio::post after real RPC callback: physical transports/running must drain and stop complete; do not broaden failure injection into unrelated Asio allocation','Run all actual RoomCoordinator tests, especially slow/lost reply, epoch reload stale-probe, retained hints, closing/reuse and stop loan cases','Normal broader96+3smoke plus unchanged mandatory SAN as parent schedules; no relaxation or source edits until released'])
(out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps({k:v for k,v in manifest.items() if k not in ('focused_regression','safety_checks','causal_red_plan')},indent=2))
print('focused cases',len(names))

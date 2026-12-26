from pathlib import Path
import difflib,hashlib,json
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');out=root/'.cache/day35-worker/fixture-determinism-proposal';p=out/'RoomWorkerTest.proposed.cpp';s=p.read_text();start=s.rfind('TEST(',0,s.index('FailedReadyRingAllocationStillFinishesQuiescentShutdown'));block=s[start:]
old='''    ASSERT_TRUE(h.until(
        [&] { return h.worker->stats().activeJobs == 97; },
        3s // Fixture resource guard; this is not a tick-lag SLO.
    ));'''
new='''    // Real admission is an event condition under the existing finite fixture guard,
    // independent of consumer pause duration and the tick-lag SLO.
    ASSERT_TRUE(h.until([&]{return h.worker->stats().activeJobs==97;}));'''
assert old in block;block=block.replace(old,new)
old='std::vector<std::optional<arena::rpc::Response>> replies(97);';assert old in block
block=block.replace(old,'auto replies=std::make_shared<std::vector<std::optional<arena::rpc::Response>>>(97);')
block=block.replace('replies.size()','replies->size()').replace('[&, i](auto r)','[replies, i](auto r)').replace('replies[i]','(*replies)[i]').replace('const auto& reply : replies','const auto& reply : *replies')
s=s[:start]+block;p.write_text(s)
source=root/'tests/room/RoomWorkerTest.cpp';(out/'proposed.patch').write_text(''.join(difflib.unified_diff(source.read_text().splitlines(True),s.splitlines(True),fromfile='a/tests/room/RoomWorkerTest.cpp',tofile='b/tests/room/RoomWorkerTest.cpp')))
(out/'manifest.json').write_text(json.dumps({'stage':'proposed cache only; not applied or built','base_source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'proposed_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'independent_500ms_busy_case_unchanged':True,'destroy_timeout_seconds_unchanged':2,'all_kernel_tasks_counted':True,'event_admission_guard':'existing Harness.until default3s finite guard, not throughput/ticklag acceptance','failure_callback_lifetime':'shared-owned reply vector outlives assertion-triggered teardown'},indent=2)+'\n')
print((out/'proposed.patch').read_text())
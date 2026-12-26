from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');out=root/'.cache/day35-worker/fixture-determinism-proposal';out.mkdir(exist_ok=True);p=root/'tests/room/RoomWorkerTest.cpp';s=p.read_text()
s=s.replace('std::atomic<bool> cpuEntered{false};','''std::atomic<bool> cpuEntered{false};
// Test-only pause applies exclusively to the ready-ring fault setup.
std::atomic<std::uint64_t> pausedRoom{0};
std::atomic<bool> pauseEntered{false};''',1)
point=s.index('    if (slowRoom.load() == image.actor.roomId.value())')
s=s[:point]+'''    const auto room=image.actor.roomId.value();
    if (pausedRoom.load()==room)
    {
        pauseEntered.store(true);
        pauseEntered.notify_all();
        while(pausedRoom.load()==room) pausedRoom.wait(room);
    }
'''+s[point:]
start=s.index('TEST(RoomWorker, DestroyWithQueuedAndComputingJobsJoinsRealThreads)');end=s.index('TEST(',start+5);block=s[start:end]
block=block.replace('''    const auto threads = threadCount(), fds = descriptors();''','''    // Initialize any process runtime's first-thread helpers before measuring
    // every actual kernel task; no thread is filtered from the baseline.
    std::thread([] {}).join();
    const auto threads = threadCount(), fds = descriptors();''',1);s=s[:start]+block+s[end:]
start=s.rfind('TEST(',0,s.index('FailedReadyRingAllocationStillFinishesQuiescentShutdown'));block=s[start:]
block=block.replace('''    slowRoom.store(7);
    cpuEntered.store(false);''','''    pausedRoom.store(7);
    pauseEntered.store(false);''',1)
block=block.replace('''            slowRoom.store(0);
            failScheduling.store(0);''','''            pausedRoom.store(0);
            pausedRoom.notify_all();
            failScheduling.store(0);''',1)
block=block.replace('cpuEntered.load()', 'pauseEntered.load()')
block=block.replace('''        250ms
    ));''','''        3s // Fixture resource guard; this is not a tick-lag SLO.
    ));''',1)
block=block.replace('''    failScheduling.store(4);
''','''    failScheduling.store(4);
    pausedRoom.store(0);
    pausedRoom.notify_all();
''',1)
s=s[:start]+block;(out/'RoomWorkerTest.proposed.cpp').write_text(s)
import difflib
(out/'proposed.patch').write_text(''.join(difflib.unified_diff(p.read_text().splitlines(True),s.splitlines(True),fromfile='a/tests/room/RoomWorkerTest.cpp',tofile='b/tests/room/RoomWorkerTest.cpp')))
print((out/'proposed.patch').read_text())
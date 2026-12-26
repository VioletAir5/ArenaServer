import hashlib
import shlex
import subprocess
import sys
from pathlib import Path

build, out = map(Path, sys.argv[1:3])
tag = sys.argv[3]
tracked = Path('tests/lobby/RoomCoordinatorTest.cpp')
baseline = tracked.read_text()
source = out / (tag + '.cpp')
source.write_text(baseline)
text = baseline
test = text.index('RoomCoordinator, TwoFullB64SubmissionsShareOneAuthorityTransaction')
warmup_at = text.index('    // Complete a genuine first pulse', test)
assertion_at = text.index('    ASSERT_TRUE(s.until(', warmup_at)
end = text.index('    const auto warm =', assertion_at)
line = text[assertion_at:end]
assert line.endswith('    ));\n')
probe = '''    )) << [&] {
        const auto now = Authority::Clock::now();
        const auto current = s.authority->snapshot();
        const auto co = s.coordinator->stats();
        const auto ah = s.authority->stats();
        const auto wa = s.a->stats();
        const auto wb = s.b->stats();
        const auto pending = std::count_if(rooms.begin(), rooms.begin() + 128,
            [&](const auto id) { return current->directory->find(id)->image.logicalTick == 0; });
        return "[DEBUG-room-b64] warmup_pending=" + std::to_string(pending)
            + " elapsed_ms=" + std::to_string(std::chrono::duration_cast<std::chrono::milliseconds>(now-s.origin).count())
            + " clock_slack_ms=" + std::to_string(std::chrono::duration_cast<std::chrono::milliseconds>(s.now()+1s-now).count())
            + " active_workers=" + std::to_string(co.healthyWorkers)
            + " rpc=" + std::to_string(co.rpcInflight)
            + " inflight=" + std::to_string(co.inflight)
            + " wal=" + std::to_string(co.walInflight)
            + " queued=" + std::to_string(co.queuedDataActions)
            + " applied=" + std::to_string(co.applied)
            + " rejected=" + std::to_string(co.rejected)
            + " authority_rejected=" + std::to_string(ah.rejected)
            + " authority_pending=" + std::to_string(ah.pending)
            + " wal_pending=" + std::to_string(ah.journal.pending)
            + " worker_dropped=" + std::to_string(wa.dropped+wb.dropped)
            + " worker_jobs=" + std::to_string(wa.activeJobs+wb.activeJobs)
            + " execute_ok=" + std::to_string(a.executions+b.executions)
            + " stage_requests=" + std::to_string(a.stages.size()+b.stages.size())
            + " activation_requests=" + std::to_string(a.activations.size()+b.activations.size());
    }();
'''
text = text[:assertion_at] + line[:-len('    ));\n')] + probe + text[end:]
if tag == 'clock':
    old = '    std::atomic<std::int64_t> elapsed{0};'
    assert text.count(old) == 1
    text = text.replace(old, old + '\n    bool realClock{false};')
    old = 'return origin + std::chrono::milliseconds(elapsed.load());'
    assert text.count(old) == 1
    text = text.replace(old, 'return realClock ? Authority::Clock::now() : origin + std::chrono::milliseconds(elapsed.load());')
    # Enable before change is visible to any executor. Preserve scheduled phase
    # in the real fixture by continuing explicit requestTick calls.
    init = '        std::optional<std::size_t> maxCommands = std::nullopt\n    )\n    {'
    assert text.count(init) == 1
    text = text.replace(init, '        std::optional<std::size_t> maxCommands = std::nullopt,\n        bool useRealClock = false\n    ) : realClock(useRealClock)\n    {')
    old = 'Stack s(129, authorityCodecMaxBytes, 256);'
    assert text.count(old) == 1
    text = text.replace(old, 'Stack s(129, authorityCodecMaxBytes, 256, std::nullopt, true);')
    # Remove the artificial three-second lead so it does not age real leases.
    end_probe = text.index('    const auto qualified =', text.index('RoomCoordinator, TwoFullB64SubmissionsShareOneAuthorityTransaction'))
    head = text[:end_probe]
    start_fake = head.rindex('    // Authority deadlines use the real steady clock.')
    text = head[:start_fake] + text[end_probe:]
    # Compute the actual retained deadline check from the clock the test uses.
    text = text.replace('    const auto candidateNow = s.origin + std::chrono::milliseconds(\n                                             candidateElapsed\n                                         );', '    const auto candidateNow = s.now();', 1)
source.write_text(text)
stem = 'arena_lobby_room_coordinator_tests'
lines = (out/'room-build-commands').read_text().splitlines()
original_source = tracked.resolve()
compile_args = shlex.split(next(line for line in lines if ' -c ' + str(original_source) in line))
assert '-fsanitize=thread' in compile_args
o = compile_args.index('-o')
original_object = compile_args[o+1]
obj = out/(tag+'.o')
compile_args[o+1] = str(obj)
compile_args[compile_args.index('-MF')+1] = str(out/(tag+'.d'))
compile_args[compile_args.index('-MT')+1] = str(obj)
compile_args[compile_args.index(str(original_source))] = str(source)
link = shlex.split(next(line for line in lines if ' -o tests/lobby/' + stem + ' ' in line))
link = link[2:-2]
assert original_object in link
link[link.index(original_object)] = str(obj)
exe = out/(tag+'-room-tests')
link[link.index('-o')+1] = str(exe)
for cmd in (compile_args, link):
    subprocess.run(cmd, cwd=build, check=True)
print(exe, hashlib.sha256(source.read_bytes()).hexdigest(), flush=True)

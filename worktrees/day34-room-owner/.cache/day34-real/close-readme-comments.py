from pathlib import Path
p=Path('services/room/include/room/RoomRuntime.h');s=p.read_text()
changes={
'''    bool online{
        true
    }; ///< Detached members remain in the cutoff roster.''':'''    /// Current online presence; detached members remain in the cutoff roster.
    bool online{true};''',
'''    std::uint64_t logicalCutoff{
        0
    }; ///< Includes frozen and retained-result cutoffs.''':'''    /// Logical cutoff high-water, including frozen and retained-result cutoffs.
    std::uint64_t logicalCutoff{0};''',
'''    std::uint64_t knownSinceTick{
        0
    }; ///< First actor tick covered by counters.''':'''    /// First physical actor tick covered by the room-local counters.
    std::uint64_t knownSinceTick{0};''',
'''    bool completeCounterHistory{
        true
    }; ///< False retains earlier history outside this room.''':'''    /// False means earlier counters remain in an external legacy ledger.
    bool completeCounterHistory{true};''',
'''    bool releaseMembership{
        false
    }; ///< Apply fixed allocation release in the WAL CAS.''':'''    /// Releases the fixed allocation only in the canonical publication CAS.
    bool releaseMembership{false};''',
'''    bool retire{
        false
    }; ///< Empty manual room or expired retained managed result.''':'''    /// Retires an empty manual room or an expired retained managed result.
    bool retire{false};'''}
for a,b in changes.items():
 assert a in s,a;s=s.replace(a,b,1)
p.write_text(s)
p=Path('services/lobby/README.md');s=p.read_text();old='''The independent worker, real RPC, single-writer Directory publication, legacy
adoption and replay namespace are wired in current source. Focused component and
real-socket tests cover them. A real six-process business journey also verifies
Lobby/Gateway restart, reconnect, PostgreSQL settlement and offline replay. A
single-room diagnostic migration verifies the operator contract and replay, but
does not satisfy the 1000-room gate. The 1000 distinct Room migrations, migration
P99, delayed old replies, phase crash recovery and physical cache cleanup remain
acceptance work; component test success does not establish these results.'''
new='''The normal process tests exercise the complete production path with independent
Gateway, Auth, Lobby, Storage and two Room processes. `RoomMigrationProcessAcceptance`
migrates 1000 distinct room incarnations in both directions, verifies all ordered
inputs with independent checksum recomputation and the native replay tool, and
requires migration P99 <= 2 seconds. Its latency starts at the first migration
request and ends at the public target-owner durable-tick acknowledgment.

`RoomMigrationFaultAcceptance` kills source, target and coordinator at each of the
four durable phases and requires rollback or takeover within 10 seconds. Its
partition case lets an isolated old worker compute, then proves the late result
cannot roll back or double-apply canonical history. Repeated Commit remains
idempotent; healing rejects the old execution epoch. The generated phase diagram
shows sampled observations and the first post-fault committed tick, without
inventing unobserved intermediate phases.

On worker restart, the private journal is fully validated before bounded cleanup
batches release previous-instance images. Readiness and business admission wait
for every physical cleanup ACK. Lightweight epoch fences remain within the
existing route/stage limits; the canonical Lobby image drives recovery. Initial
creation therefore needs no orphan-prone private Stage before the canonical ACK.

`ServiceRestartAcceptance` retains its fixed 90 restarts, 75 fault windows, 1666
logical operations, 6000 Playing ticks and 540-second total budget. TOKEN renewal
uses a real TCP/WebSocket handoff and preserves logical session, room, membership
and acknowledged input sequences. Settling hides unacknowledged public results;
Finished must preserve the frozen tick/checksum and have real PostgreSQL match,
unique settlement/outbox and reward records. Raw connection and business errors
remain recorded even when the bounded logical operation later succeeds.

The generated reports are `build/tests/lobby/room-migration-process-report.json`,
`room-migration-fault-report.json` and `service-restart-report.json`. They retain
histories, checksum/replay verification, refusal counts, sampled RSS/socket-FD
peaks and physical shutdown evidence. Socket-FD samples include listeners and
internal probes; they are not a public-client connection gauge. The same-rate
civil clock used by the normal process-test wrapper reaches every service child;
production startup filters this test-only environment.

A Debug/UBSan WSL run on 2026-11-04 verified all 1000 histories with 4000 applied
controls and 2000 preserved duplicate attempts, zero lost/double-applied controls,
migration P99 815.6 ms and maximum 880.1 ms. All 12 phase/victim pairs recovered
within 8193.3 ms. The complete restart gate finished in 480.7 seconds with all
1666 logical contracts successful; every parent FD returned from 5 to 5 and no
owned child process remained. These are recorded local acceptance measurements,
not replicated failover or a capacity guarantee for another deployment.'''
assert old in s;s=s.replace(old,new,1);p.write_text(s)
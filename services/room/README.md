# Room runtime

The production Room service is the independent `ArenaRoom` executable. Gateway
forwards authenticated requests to Lobby; Lobby commits ordered ingress and
canonical Room images, while Room workers calculate isolated proposals.

## Production ownership

| Component | Owner and responsibility |
| --- | --- |
| `RoomActor` | A deterministic integer simulation, constructed and destroyed on its computation thread |
| `RoomRuntime` | A value kernel: an immutable base and ordered cutoff produce a proposal and replay record |
| `RoomWorker` | One owner strand for private routes/cache/WAL, per-room FIFO queues and a bounded CPU pool |
| `RoomCoordinator` | Lobby-side RPC orchestration and instance/epoch fencing; no local simulation |
| `LobbyAuthority` | The single canonical transaction owner; publication follows the actual complete WAL ACK |

A worker Execute never updates canonical state or its private active cache.
It receives the current canonical base from Lobby. After the first activation
for a worker UUID and ownership epoch, its private cached image may lag behind
that base. Migration transfers the canonical image; a restarted worker UUID,
new ownership epoch or new room incarnation requires its own activation.

### Bounded computation and control

Execute admission retains actual operation counts and encoded request bytes
until computation and owner completion have ended. Each room has one FIFO and
at most one computation in flight. A ready-ring visit dispatches one complete
cutoff whose operation count fits `messageBudget`; the terminal Tick counts as
an operation. Over-capacity admission explicitly returns `OVERLOADED`.

Stage, Activate, Freeze and Retire remain serialized through the private-cache
control lane. Pure computations on other active rooms can proceed while an
unrelated control job waits for disk. CPU tasks never access mutable cache
state. The owner checks the active route, worker instance, epoch and private
journal availability before dispatch and before returning a proposal. Lobby
still validates the exact canonical base and ordered ingress before publishing.

Completion notification is prepared before CPU dispatch. A finished task
releases its request capture and wakes the existing owner wait. Cancellation
does not release its physical credit while calculation is still running.
Stop fences admission, drains queued work and waits for real CPU, RPC and
journal cleanup. Private-journal failure rejects both new and returning work.

| Environment setting | Default | Meaning |
| --- | --- | --- |
| `ARENA_ROOM_MAX_INFLIGHT` | 32 | Physical control and Execute jobs together |
| `ARENA_ROOM_MAX_ROOM_JOBS` | 4 | Execute jobs per room; also capped at half the global limit |
| `ARENA_ROOM_MAX_PENDING_BYTES` | 4194304 | Encoded Execute request bytes retained globally |
| `ARENA_ROOM_MAX_ROOM_PENDING_BYTES` | 262144 | Encoded Execute request bytes per room |
| `ARENA_ROOM_MAX_PENDING_OPERATIONS` | 8192 | Retained ordered operations globally |
| `ARENA_ROOM_MAX_ROOM_PENDING_OPERATIONS` | 1028 | Retained ordered operations per room |
| `ARENA_ROOM_MESSAGE_BUDGET` | 257 | Maximum actual operations in one ready-ring visit |
| `ARENA_ROOM_COMPUTE_THREADS` | 4 | Independent CPU slots; supported range is 2..32 |

Global admission also reserves capacity between control and data work. A global
limit of one is a serial configuration. Encoded-byte credits are not a total
RSS measurement: decoded CPU state, transport buffers, cache snapshots and
journal storage have separate bounds. Passive C++ statistics expose retained
operations/bytes, CPU loans, the largest dispatched operation count and rejects;
the process's stopped log includes their final values.

The 100,000 messages/s hotspot plus 1,000 ordinary rooms with P99 canonical tick
lag <=10 ms is **not yet accepted**. Authority scheduling and retained replay
capacity still require their own verification. The legacy timing description
below does not establish that distributed performance guarantee.

## Legacy in-process library reference

The following sections describe the retained `RoomService` in-process library
and its tests. Their Gateway-local ownership and restart limitations are not
the production `ArenaRoom` / Lobby path described above.

## Ownership and mailbox

`RoomActor` owns room identity, deterministic simulation and replay state.
`RoomService` separately owns the managed domain `Room` and `Battle` lifecycle
entities on the same fixed management owner. Foreign access to actor state throws before
reading it; foreign destruction terminates. An actor needs no simulation mutex.
The gateway currently uses one base owner for all rooms, separately from its
connection workers. Moving a live actor between threads is unsupported.

Connection owners capture authenticated values and submit to `RoomService`.
Its mutex protects admission and copied commands only. Producers never post a
world mutation or hold a pointer to a player, actor, connection or input buffer.
The owner swaps out the mailbox at a tick cutoff, releases the mutex, checks
authority, and calls each actor's `step`. Callbacks run after room iteration,
outside the lock; their dispatcher completion posts to the original connection.

Default limits are 128 initialized actors, 1024 pending commands globally,
256 per room, 64 members per actor and 256 input attempts per tick. Snapshot
requests consume mailbox slots too. Rejected admission returns `false` and
does not call the completion. Stop closes admission under the same mutex,
cancels the timer, destroys actors on owner and settles remaining commands
once with unavailable. A ready timer from before cancellation has no effect.

## 20 Hz scheduling

The interval is exactly 50 ms. The next deadline is advanced from the previous
absolute deadline, so callback duration does not accumulate as timer drift.
Every active simulation advances without client traffic; retained Finished
results stay frozen. Each simulation tick uses the
same integer update rule; the clock determines only when to run it.

After a stall, the service runs at most four catch-up steps per timer callback.
If still behind, it advances to the next future wall slot and increments
`skippedWallSlots`. Logical tick numbers remain contiguous; skipped wall slots
do not imply skipped logical tick IDs. This is bounded catch-up, not a hard
real-time guarantee or unlimited simulation of elapsed wall time. A timer
failure stops the service and closes admission.

## Membership and recovery

Manual RoomJoin/RoomLeave still manipulate bounded legacy rosters. Their
RoomSnapshot (52/53) lazily initializes an actor and can fail at the runtime
limit. Server-managed rooms instead come from atomic two-player matchmaking
allocation and open their actor/lifecycle immediately. Manual joins cannot
enter managed room IDs or move managed participants; leave cannot bypass an
active managed lifecycle. Input (50/51) requires snapshot incarnation and
membership epoch and never recreates an actor. No input trusts client identity
or a target room.

At each cutoff the owner copies the complete `OnlineRegistry::roomMembers`
roster, including Detached members in grace. Applied commands must match the
current PlayerId, logical SessionId, connection ID, transport epoch, room and
membership epoch. JWT recovery changes the transport fence but preserves the
logical member and input sequence. A real move/leave increments `roomEpoch`;
rejoining the same room after leaving resets that player's simulation state.
An idempotent same-room join does not reset it. Fresh password login also resets
the logical membership. Empty manual rooms reclaim their actors on the next
tick without new traffic. Managed rooms keep their fixed two-member cohort
through grace; missing/replaced/expired membership ends the match with a typed
result. Finished actors retain their frozen state until result retention ends.

A recreated actor receives a process-local, nonwrapping incarnation. Old inputs
cannot address its replacement. This fence is not persistent across process
restarts; process-local sessions and room state are not durable recovery.

## Input and reference state

Each member starts at `(0, 0)` with last sequence zero. An input contains a
nonzero uint64 sequence and signed `dx`, `dy`, each in `[-1, 1]`. Each Applied
input moves one integer grid step, clamped to `[-positionLimit, positionLimit]`
using an int64 intermediate; the default limit is 1000000.

The actor reconciles the entire roster, then canonically sorts attempts by
PlayerId, SessionId, membership epoch, sequence, dx and dy. Thus sequences 2
and 1 arriving in one cutoff execute as 1 then 2. Different cutoffs remain
different logs; a gap is rejected rather than buffered indefinitely.

| Result | Meaning |
| --- | --- |
| Applied | Exactly the next contiguous sequence; changes position and last input |
| Duplicate | Same last sequence and controls; no second movement |
| Gap | Greater than the next contiguous sequence; retry after filling the gap |
| Stale | Older than the retained last sequence; no state change |
| Conflict | Different controls for the same member/sequence |
| NotMember | Input does not belong to a member of this cutoff roster |
| Invalid | Zero sequence/epoch or controls outside the permitted range |

All conflicting controls for one member/sequence **within the same batch**
receive Conflict, including otherwise invalid/nonmember attempts. They do not
advance that sequence. Other attempts check validity, membership, then sequence.
Exact same-batch duplicates apply once. Results map back to caller input order.
Sequence and tick identities never wrap. A rejection does not consume sequence.

The kernel does not own a domain lifecycle entity. Managed `RoomService`
instances drive domain Room/Battle transitions on their owner. Integer movement
remains an explicit reference update rule, not general combat logic or autonomous
movement from held controls.

## Managed readiness, play and result

The production owner receives one committed pair, binds both logical sessions
atomically in `OnlineRegistry`, and opens a fixed two-player managed room.
Both MatchTickets append the same `room_id` at field 13. The queue releases its
assignment fences after this handoff; registry room membership prevents another
match admission. A failed room opening rolls back allocation.

The visible lifecycle is Forming → Ready → Playing → Settling → Finished.
Both ready flags produce Ready at a tick cutoff; a following cutoff starts
Playing. Only Playing accepts controls. The owner counts successful Playing
ticks independently of forming ticks and wall-clock delay. At the duration
limit it creates one immutable result and freezes simulation; the next cutoff
releases both registry memberships and seals recording. It also settles on a
missing/replaced/expired cohort member or readiness timeout. No client finish
or winner command exists.

| Request / response | IDs | Authenticated value contract |
| --- | --- | --- |
| RoomReady | 54 / 55 | ready flag, actor incarnation, membership epoch; managed status reply |
| RoomStatus | 56 / 57 | current managed state or the same logical session's latest retained result |
| Settlement | 58 / 59 | nonzero match ID; immutable result for the same player/session participant |

Status includes the canonical snapshot, phase, match ID, readiness/presence,
start/finish tick, played/duration ticks and optional settlement. The snapshot
restores incarnation/member fences, position and last sequence. Connection
owners capture authenticated values; management rechecks transport generation
and logical membership before mutation. A late command from the old connection,
actor or membership cannot ready or control a replacement.

JWT recovery during grace preserves the actor, readiness and last input
sequence while replacing transport authority. Detached members stay in the
fixed cohort and cannot submit input until recovered. After Finished clears
room membership, status/result queries still work for that current logical
session within retention; a fresh password session cannot claim the old result.

Result ID equals match ID. Both participants observe the same final tick,
checksum and full player state. The stub always returns winner zero (draw),
with reason Completed (1), MemberUnavailable (2) or ReadyTimeout (3). It has no
currency, ranking, external persistence or restart recovery. Retained finished
actors/results consume the same bounded room capacity until expiry or stop.

| Gateway environment | Default | Bound |
| --- | --- | --- |
| `ARENA_BATTLE_TICKS` | `100` | 1..72000 successful Playing ticks |
| `ARENA_READY_TIMEOUT_TICKS` | `600` | 1..72000 pre-start ticks |
| `ARENA_RESULT_RETENTION_MS` | `60000` | 1..3600000 milliseconds |

## Checksums and replay

Every successful step, including an empty-input tick, publishes a checksum.
Version 1 uses FNV-1a64 with offset 14695981039346656037 and prime 1099511628211.
The byte schema is explicit little endian:

```text
u64 version, roomId, incarnation, tick
u32 positionLimit
u64 playerCount
for each player in ascending PlayerId:
  u64 playerId, sessionId, membershipEpoch
  u32 x, y
  u64 lastSequence
  u32 lastDx, lastDy
```

Signed values use their modulo-2^32 unsigned conversion. The hash excludes
timestamps, addresses, padding, STL container order and the checksum field.
It is a deterministic diagnostic checksum, not cryptographic integrity.
Readiness, presence, lifecycle phase and result metadata are not part of this
version-one kernel hash/archive schema. Offline replay validates kernel state;
it does not independently recompute the managed lifecycle or an economic effect.

The bounded journal retains 200 ticks (10 seconds at an unstalled 20 Hz),
including the full canonical roster, **all** attempted inputs and checksum
for each tick. A rolling checkpoint contains the state before the oldest
retained tick. `replayLog()` exports owned values on owner. `RoomActor::replay`
validates the checkpoint and canonical contiguous records, reexecutes every
step, and checks every checksum. Same initial checkpoint, configuration,
incarnation and tick input records produce the same checksum sequence.
This does not promise the same cutoffs for arbitrary network arrival timing.

The rolling journal remains an in-memory diagnostic window. Each successful
`TickResult` also owns its complete canonical `record`; optional archive output
retains the initial checkpoint and every committed record independently of
`historyTicks`. Offline replay accepts archives longer than that rolling limit,
retains only one working journal tick, and reports the first failing absolute
tick with recorded and computed checksums. A later malformed record does not
hide an earlier deterministic mismatch in an already decoded log.

Tick commit prepares throwing allocations, including the exported record,
before changing live state; a failed core step leaves state/journal unchanged.
A reply allocation failure or connection timeout can happen after commit:
retry the same sequence and inspect the returned state. A later input may make
an older retry Stale. Archive admission/storage failure likewise does not roll
back a simulation commit.

## Persistent archive and offline CLI

`ReplayWriter::create(path, config, checkpoint)` writes an initial header;
`append(record)` writes the next complete cutoff, including empty ticks and
rejected attempts. `finish()` writes the required completion footer, flushes
and closes. Destruction alone never writes a footer. A failed append/write is
terminal; an interrupted or failed stream must not be advertised as complete.
`writeReplayFile` and `readReplayFile` provide owned-log convenience APIs.

The version-one `.areplay` format has no native structs, host endianness,
timestamps or external JSON/protobuf dependency. Every integer is little
endian; signed 32-bit fields use their exact two's-complement bit pattern.

| Section | Fields in order |
| --- | --- |
| File identity | 8 bytes `AREPLAY\0`; u32 format version `1`; u32 checksum version `1` |
| ActorConfig | u64 maxMembers, maxInputsPerTick, historyTicks; i32 positionLimit |
| Initial checkpoint | u64 roomId, incarnation, tick, checksum; u32 player count; complete canonical players |
| Checkpoint player | u64 playerId, sessionId, membershipEpoch; i32 x, y; u64 lastSequence; i32 lastDx, lastDy |
| Tick frame | u32 tag `0x4b434954` (`TICK`), u32 payload bytes; u64 tick, checksum; u32 member count, input count; full members then ordered inputs |
| Member | u64 playerId, sessionId, membershipEpoch |
| Input attempt | member; u64 sequence; i32 dx, dy, including values rejected by simulation |
| Completion frame | u32 tag `0x21444e45` (`END!`), u32 payload bytes `16`; u64 record count, final absolute tick |

The fixed header is 80 bytes before 48-byte checkpoint players. Tick payload
length is exactly `24 + 24*memberCount + 40*inputCount`; the completion frame
is 24 bytes. The reader checks versions, frame lengths and bounded counts
before allocation, requires the footer, and rejects trailing bytes. Defaults
bound a file to 64 MiB, 1000000 ticks, 4096 configured members, 65536 attempts
per tick and 1000000 configured rolling-history ticks. Actual cutoffs must also
fit the recorded ActorConfig. Callers may supply stricter `ReplayFileLimits`.
Decoded ownership containers and the checksum report remain bounded by these
limits; this is a diagnostic archive rather than a cryptographic audit log.

```bash
cmake --build build --target arena_replay -j2
./build/services/room/arena_replay /safe/local/path/session.areplay
./build/services/room/arena_replay /safe/local/path/session.areplay --report /safe/local/path/report.json
```

The tool always writes one valid JSON object to stdout and optionally the same
report to the requested file. Exit `0` means validated; `1` means the first
checkpoint/tick checksum mismatch; `2` means invalid input/arguments, a resource
bound or I/O failure. A report path aliasing the input is rejected. Report-file
write failure also returns `2` with an `io` report on stdout. Fields are:

```json
{"status":"ok","reason":"replay validated","failed_tick":null,"expected_checksum":null,"actual_checksum":null,"checkpoint_tick":"0","final_tick":"1","final_checksum":"123","checksums":[{"tick":"1","checksum":"123"}]}
```

The numeric values above only illustrate the JSON schema. All uint64 values
are decimal strings, including zero, so JavaScript consumers do not lose
precision. `checksums` contains every successfully replayed tick, excluding
the checkpoint; on failure it is empty. `failed_tick`, `expected_checksum` and
`actual_checksum` identify the first semantic failure where available; file
header/framing failures may have no tick or state hashes. `status` is `ok`,
`desync`, `invalid` or `io`.

## Optional live recording

Set `ARENA_REPLAY_DIR=/safe/local/path` before starting the gateway to enable
recording for its authenticated `RoomService`. Each run creates a separate
subdirectory. The management owner submits owned initial state and full
committed records to `ReplayRecorder`; one private writer thread performs disk
I/O without accessing actors or network connections. Queue count/bytes, active
streams and per-file limits are bounded. Room reclamation and service stop seal
the accepted stream; recorder stop drains accepted work and joins outside the
latency-sensitive simulation step.

Only streams successfully finished and closed are renamed from `.part` to
`.areplay`. Queue rejection or disk error invalidates that archive, retains a
failure indication and does not roll back the room. Inspect recorder completed,
failed, rejected, active/queued bytes and last-error metrics; a missing archive
is not proof that no simulation ran. An incomplete `.part` is never accepted
as a complete recording merely because its filename exists. Flush/close do
not issue `fsync`, so this does not promise power-loss durability or persistent
room/session recovery after a server restart.

## Observability and verification

`event=room_tick` records room ID, incarnation, logical tick and checksum after
each commit. Shutdown prints `ROOM_COUNTS`: actors, total successful actor
steps, Applied, actor-rejected, Duplicate and skipped wall-slot counts. Actor
rejections count typed core results, excluding transport/auth/admission errors.

```bash
cmake -S . -B build
cmake --build build --target arena_room_tests -j2
./build/tests/room/arena_room_tests
ctest --test-dir build --output-on-failure -R '^RoomTransport_'
```

Tests cover independent checksum encoding, seeded reference-model logs,
permutation invariance, bounded checkpoint replay, malformed logs, owner checks,
32 simultaneous producers, stop races, deadline/catch-up behavior and real
epoll/Asio timers. Network tests cover TCP with 0/4 workers and WebSocket,
JWT recovery, membership and actor replacement fences and resource reclamation.

The production-main journey procedure uses real file-backed PBKDF2 accounts,
TCP/WebSocket bots, automatic allocation, ready/start, controls, RST recovery,
grace expiry, idempotent result queries and saved-kernel replay. After building
the application and tool, run:

```bash
python3 tests/room/FullJourneyIntegrationTest.py build/services/gateway/app/ArenaServer build/services/room/arena_replay --report-dir /tmp/arena-journey
```

This command documents the acceptance procedure; actual pass/failure evidence
belongs to its generated report and task verification record.

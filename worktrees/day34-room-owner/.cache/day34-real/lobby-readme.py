from pathlib import Path
p=Path('services/lobby/README.md');s=p.read_text()
s=s.replace('''`ArenaLobby` owns online sessions, reconnect grace, tickets, room allocation and
20 Hz room state.''','''`ArenaLobby` owns online sessions, reconnect grace, tickets, room reservations,
explicit owner routes and the canonical journal. Independent `ArenaRoom` processes
compute room state at durable 50 ms cutoffs.''')
s=s.replace('''                                +------------------+
''','''                                +------------------+
                                |
                                +-> Room-a / Room-b (isolated room proposals)
''',1)
s=s.replace('''MatchQueue and RoomService remain local Lobby owners; tick computation performs
no RPC or disk I/O.''','''MatchQueue remains local to Lobby. RoomRuntime executes only in Room workers;
Lobby retains immutable worker values rather than a local RoomService instance.
A worker cannot call Lobby or Storage. Tick computation itself performs no RPC or
disk I/O; orchestration installs committed images and submits isolated proposals.''')
s=s.replace('''OnlineRegistry, MatchQueue and RoomService models from the latest immutable
checkpoint.''','''OnlineRegistry and MatchQueue models from the latest immutable checkpoint.
RoomDirectory candidates compose with those models through the same journal
writer; no worker owns a second copy of session authority.''')
s=s.replace('''Control commands run promptly. Room commands enter the same bounded mailbox and
share one 50 ms cutoff.''','''Control commands run promptly. A room command first enters the durable ordered
inbox. After lease expiry and Registry maintenance, Authority appends a bounded
50 ms cutoff containing the exact roster and relevant current authorization tuples.
RoomCoordinator sends a prefix ending at that cutoff to its exact qualified owner.
The worker returns one complete image, compact command results and a replay delta.
Authority publishes the image, immutable responses, membership effects and replay
extent in one journal CAS. Public replies wait for this final acknowledgment.
Cancellation after ingress acknowledgment does not delete the accepted command.
Each cutoff reserves mailbox capacity and never exceeds the worker command bound.''')
s=s.replace('''checks their checksums and complete continuity against the committed actor.''','''checks structural continuity and final image identity without running a local
simulation. The offline replay tool recomputes every recorded physical checksum.''')
s=s.replace('''`LobbyService` performs Auth/Storage RPC outside candidates''','''`LobbyService` performs Auth/Storage RPC and RoomCoordinator performs Room RPC
outside candidates''')
s=s.replace('''PostgreSQL acknowledgment followed by a new Lobby journal acknowledgment exposes
Finished and releases membership.''','''PostgreSQL acknowledgment is recorded with an ordered trusted SettlementAck in
the same Lobby journal transaction. The next worker cutoff proposes Finished;
its final Lobby journal acknowledgment exposes Finished and releases membership.''')
s=s.replace('''| Lobby | `ARENA_LOBBY_TOKEN`, `ARENA_AUTH_TOKEN`, `ARENA_STORAGE_LOBBY_TOKEN`, `ARENA_LOBBY_STATE_DIR` |''','''| Lobby | `ARENA_LOBBY_TOKEN`, `ARENA_AUTH_TOKEN`, `ARENA_STORAGE_LOBBY_TOKEN`, `ARENA_ROOM_TOKEN`, `ARENA_ROOM_NODES`, `ARENA_LOBBY_STATE_DIR` |
| Each Room | `ARENA_ROOM_TOKEN`, exact `ARENA_NODE_ID`, `ARENA_ROOM_STATE_DIR` |''')
s=s.replace('''Default loopback RPC ports are Storage 7105, Auth 7101 and Lobby 7102.''','''Default loopback RPC ports are Storage 7105, Auth 7101, Lobby 7102 and the two
Room nodes 7103/7104.''')
s=s.replace('''Recovery assembles complete replay histories and can use more peak memory than
individual-segment validation; file capacity is not a RAM requirement estimate.''','''Offline export assembles complete replay histories and can use more peak memory
than individual-segment validation; file capacity is not a RAM requirement estimate.
Legacy Lobby checkpoints retain passive room values until a real worker has staged
an exact converted image and the single Lobby CAS has adopted it. Startup never
restores a local RoomService or evaluates room physics.''')
start=s.index('The `arena_lobby_migration` library is a tested foundation')
end=s.index('## Unified startup and offline replay',start)
s=s[:start]+'''## Room ownership and handoff

RoomDirectory stores `(room_id, incarnation)`, exact `node:instance` owner, owner
epoch, ordered ingress, immutable receipts and the latest complete worker image.
Every newly started worker has a new random instance ID. Discovery captures one
exact node; a failed existing owner is never replaced by a transport fallback.
Initial placement uses rendezvous hashing over qualified healthy workers.

RoomCoordinator drives durable Prepare -> Freeze -> Transfer -> Commit. Freeze
fences proposals at the last acknowledged image and preserves every unapplied
inbox record. Transfer requires the exact target's durable Stage receipt. Commit
increments the canonical owner epoch; only then may the target install and process
the remaining ordered prefix. Aborting uses source epoch + 2, fencing both prior
workers. The handoff's fixed eight-second deadline leaves compensation time within
the separate ten-second recovery acceptance limit; measured recovery is still
required. A crash does not renew the saved deadline.

Initial creation also stages a deterministic `initial-ROOM-INCARNATION` proof before
RoomCreate is committed. Manual reservations remain pinned until Registry join;
unused reservations expire after ten seconds. Managed reservations retain their
queue assignment until actual creation or bounded compensation. Room release and
terminal worker state publish in the same Lobby transaction. Retired Directory
records remain bounded epoch fences and replay anchors; the default 4096-route
limit includes these historical lifetimes. Worker caches have independent finite
route, stage and byte bounds.

Optional `ARENA_OPERATIONS_TOKEN` enables operations-only `room.migration.start`
and `room.migration.status`. Start acknowledges durable Prepare, not completed
migration. Status reports canonical phase, owner epoch, cursor, ticks and checksum.
The key `(room_id, incarnation, migration_id, source_epoch, target_node)` is
idempotent. A changed tuple conflicts. Operations credentials cannot execute public
business requests; Gateway credentials cannot start migration. Direct Lobby startup
requires `ARENA_ROOM_NODES`, for example:

```json
[{"nodeId":"room-a","host":"127.0.0.1","port":7103},
 {"nodeId":"room-b","host":"127.0.0.1","port":7104}]
```

The independent worker, real RPC, single-writer Directory publication, legacy
adoption and replay namespace are wired in current source. Focused component and
real-socket tests cover them. Full six-process business validation, 1000 distinct
Room migrations, migration P99, delayed old replies, phase crash recovery and
physical cache cleanup remain acceptance work; these results are not implied by
component test success.

'''+s[end:]
s=s.replace('''explicit `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER` and five distinct credentials:''','''explicit `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER` and six distinct credentials:''')
s=s.replace('''`ARENA_STORAGE_AUTH_TOKEN`, `ARENA_STORAGE_LOBBY_TOKEN`. Tokens''','''`ARENA_STORAGE_AUTH_TOKEN`, `ARENA_STORAGE_LOBBY_TOKEN`, `ARENA_ROOM_TOKEN`. Tokens''')
s=s.replace('''Build `ArenaServer`, `ArenaAuth`, `ArenaLobby` and the shared RPC descriptor first.''','''Build `ArenaServer`, `ArenaAuth`, `ArenaLobby`, `ArenaRoom` and the shared RPC
descriptor first.''')
s=s.replace('''| Lobby | 7102 | 17102 |''','''| Room-a | 7103 | 17103 |
| Room-b | 7104 | 17104 |
| Lobby | 7102 | 17102 |''')
s=s.replace('''`--gateway-ws-port` and each `--ROLE-health-port` option. All nine launcher ports
must be nonzero, available and distinct. Startup checks bounded HTTP
`/health/ready` responses in Storage -> Auth -> Lobby -> Gateway order;''','''`--gateway-ws-port` and each `--ROLE-health-port` option. Repeat `--room-node
NODE_ID:PORT` to configure 1..16 actual Room children and `--room-health-port
NODE_ID:PORT` for separate health ports. `--room-bin` overrides the built worker;
`--room-runtime-config` supplies their shared discovery file. All thirteen default
launcher ports (nine plus two per Room) must be nonzero, available and distinct.
Startup checks bounded HTTP `/health/ready` responses in
Storage -> Auth -> Rooms -> Lobby -> Gateway order;''')
p.write_text(s)
print('existing Lobby README aligned with current source; unrun gates explicit')
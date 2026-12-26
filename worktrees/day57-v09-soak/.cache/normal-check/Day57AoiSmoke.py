"""Exercise scoped AOI using real room membership and the public transport."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

root = Path.cwd()
main = root.parents[2]
for folder in ("lobby", "auth", "gateway/net"):
    sys.path.insert(0, str(root / "tests" / folder))
from OnlinePresenceIntegrationTest import Peer, parse, scalar, text
from PublicProcessFixture import FixtureConfig, PublicProcessFixture, ROLES, file_digest
from shared.runtime.protocol import Protocol


def git(*args):
    return subprocess.check_output(("git", *args), cwd=root, text=True).strip()


def run():
    build = root / ".cache/soak-check"
    base = Path(tempfile.mkdtemp(prefix="d57-aoi-", dir=main / ".cache"))
    paths = {
        "auth": "services/auth/ArenaAuth", "lobby": "services/lobby/ArenaLobby",
        "gateway": "services/gateway/app/ArenaServer",
        "room": "services/room/worker/ArenaRoom",
        "descriptor": "shared/generated/rpc.desc",
    }
    ports, reservations = {}, []
    try:
        for role in (*ROLES, *(r + "-health" for r in ROLES), "gateway-ws", "lobby-input-mux"):
            reservation = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            reservations.append(reservation)
            reservation.bind(("127.0.0.1", 0))
            ports[role] = reservation.getsockname()[1]
    finally:
        for reservation in reservations:
            reservation.close()

    pg = main / ".cache/postgresql14/root/usr"
    changes = git("diff", "--name-only", "HEAD^", "HEAD").splitlines()
    files = set(changes) | {"tools/runtime/RunServices.py"}
    config = FixtureConfig(
        root, build, Path(sys.executable), pg / "lib/postgresql/14/bin",
        base / "run", git("rev-parse", "HEAD"),
        {file: file_digest(root / file) for file in files},
        {role: file_digest(build / name) for role, name in paths.items()},
        ports,
        pg_share=pg / "share/postgresql/14", pg_lib=pg / "lib/x86_64-linux-gnu",
        capacity_environment={"ARENA_TRANSPORT_LEASE_MS": "12000"},
        startup_timeout=25, max_run_seconds=120, input_mux_enabled=True,
    )
    protocol = Protocol(build / paths["descriptor"])
    read_request = protocol.message("arena.protocol.RoomSnapshotRequest")
    read_response = protocol.message("arena.protocol.RoomSnapshotResponse")
    input_request = protocol.message("arena.protocol.RoomInputRequest")
    input_response = protocol.message("arena.protocol.RoomInputResponse")
    peers = []

    def connect(ws=False):
        peer = Peer((ports["gateway-ws"] if ws else ports["gateway"], ws))
        peers.append(peer)
        return peer

    def enter(fixture, index):
        peer = connect()
        account = fixture.seed.accounts[index]
        response = parse(peer.rpc(10, text(1, account.account_name.encode()) +
                                  text(2, fixture.seed.password.encode()), 11))
        assert scalar(response, 1) == 1 and scalar(response, 4) == account.player_id
        peer.join(86)
        return peer, account.player_id, scalar(response, 2), scalar(response, 6)

    def player(state, identity):
        return next(entry for entry in state.players if entry.player_id == identity)

    def legacy(peer):
        value = read_response.FromString(peer.rpc(52, b"", 53))
        assert value.HasField("state") and not value.HasField("aoi")
        return value.state

    def move(peer, identity, state, seq, rate):
        payload = input_request(actor_incarnation=state.incarnation,
                                membership_epoch=player(state, identity).member_epoch,
                                seq=seq, dx=rate)
        result = input_response.FromString(peer.rpc(50, payload.SerializeToString(), 51))
        assert result.result == 1 and player(result.state, identity).last_seq == seq
        return result.state

    def observe(peer, * , radius=1, ack=None):
        req = read_request()
        req.aoi.radius = radius
        if ack is not None:
            req.aoi.ack.CopyFrom(ack)
        value = read_response.FromString(peer.rpc(52, req.SerializeToString(), 53))
        assert value.HasField("aoi") and not value.HasField("state") and not value.HasField("update")
        assert value.aoi.target.radius == radius
        return value.aoi

    def require_change(update, baseline, kind, identity, x):
        assert update.HasField("delta")
        assert update.delta.baseline == baseline
        assert len(update.delta.changes) == 1
        event = update.delta.changes[0]
        assert (event.kind, event.entity.player_id, event.entity.x) == (kind, identity, x)
        assert update.target.snapshot.snapshot_id > baseline.snapshot.snapshot_id

    with PublicProcessFixture(config) as fixture:
        try:
            observer, own, token, session = enter(fixture, 0)
            nearby, second, _, _ = enter(fixture, 1)
            distant, third, _, _ = enter(fixture, 2)
            full = legacy(observer)
            assert {entry.player_id for entry in full.players} == {own, second, third}
            far = move(distant, third, full, 1, 1)
            move(distant, third, far, 2, 1)
            initial = observe(observer)
            assert initial.HasField("full")
            assert [(row.player_id, row.x) for row in initial.full.entities] == [(second, 0)]

            second_state = move(nearby, second, full, 1, 1)
            changed = observe(observer, ack=initial.target)
            require_change(changed, initial.target, 2, second, 1)
            second_state = move(nearby, second, second_state, 2, 1)
            outside = observe(observer, ack=changed.target)
            require_change(outside, changed.target, 3, second, 0)
            move(nearby, second, second_state, 3, -1)
            inside = observe(observer, ack=outside.target)
            require_change(inside, outside.target, 1, second, 1)
            wider = observe(observer, radius=2, ack=inside.target)
            assert wider.HasField("full")
            assert [(row.player_id, row.x) for row in wider.full.entities] == [(second, 1), (third, 2)]

            invalid = read_request()
            invalid.aoi.radius = 257
            observer.rpc(52, invalid.SerializeToString(), error=1002)
            invalid.aoi.radius = 1
            invalid.sync.SetInParent()
            observer.rpc(52, invalid.SerializeToString(), error=1002)

            observer.close()
            resumed_peer = connect(True)
            grant = resumed_peer.login(token=token)
            assert grant["resumed"] and grant["session"] == session and grant["room"] == full.room_id
            time.sleep(.08)
            resumed = observe(resumed_peer, ack=inside.target)
            assert resumed.HasField("full")
            assert resumed.target.snapshot.session_epoch > inside.target.snapshot.session_epoch
            assert resumed.target.snapshot.snapshot_id > inside.target.snapshot.snapshot_id
            assert [(row.player_id, row.x) for row in resumed.full.entities] == [(second, 1)]
            fixture.snapshot()
        finally:
            for peer in peers:
                peer.close()

    assert fixture.closed and not fixture.attestation_failed and len(fixture.roles) == 6
    summary = {
        "commit": config.source_commit, "services": len(fixture.roles), "graceful": True,
        "aois": ["full", "move", "leave", "enter", "radius_reset", "resume_reset"],
        "transports": ["tcp", "websocket"], "fenced_invalid_requests": 2,
        "unrelated_entities_in_default_view": 0, "legacy_room_members": len(full.players),
    }
    out = root / ".cache/normal-check/day57-aoi-smoke.json"
    out.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    run()

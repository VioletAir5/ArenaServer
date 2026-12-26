"""Verify live rule publication with the real local six-role launcher."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

root = Path.cwd()
main = root.parents[2]
for directory in ("lobby", "auth", "gateway/net"):
    sys.path.insert(0, str(root / "tests" / directory))
from OnlinePresenceIntegrationTest import Peer, parse, scalar, text
from PublicProcessFixture import FixtureConfig, PublicProcessFixture, ROLES, file_digest, private_file
from shared.runtime.config import ConfigSnapshot
from shared.runtime.protocol import Protocol


class RolloutFixture(PublicProcessFixture):
    @property
    def rollout(self):
        return self.config.root / "config/lobby-rollout.json"

    def _write_runtime(self):
        super()._write_runtime()
        self.runtime_document = json.loads((self.config.root / "config/runtime.json").read_text())
        self.write_rules(1, 0)

    def write_rules(self, version, percent):
        expected = self.runtime_document | {"version": str(version), "roomMovementPercent": percent}
        staging = self.rollout.with_suffix(".pending")
        with private_file(staging) as stream:
            json.dump(expected, stream, separators=(",", ":"))
        os.replace(staging, self.rollout)

    def launcher_command(self):
        command = list(super().launcher_command())
        idx = command.index("--lobby-runtime-config") + 1
        command[idx] = str(self.rollout)
        return tuple(command)

    def _launcher_environment(self):
        return super()._launcher_environment() | {"ARENA_METRICS": "1"}


def git(*args):
    return subprocess.check_output(("git", *args), cwd=root, text=True).strip()


def run():
    head = git("rev-parse", "HEAD")
    build = root / ".cache/authority-check"
    base = Path(tempfile.mkdtemp(prefix="d56-move-", dir=main / ".cache"))
    paths = {
        "auth": "services/auth/ArenaAuth", "lobby": "services/lobby/ArenaLobby",
        "gateway": "services/gateway/app/ArenaServer",
        "room": "services/room/worker/ArenaRoom", "descriptor": "shared/generated/rpc.desc",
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
    changed = git("diff", "--name-only", "HEAD^", "HEAD").splitlines()
    pinned = tuple(set(changed) | {"tools/runtime/RunServices.py"})
    config = FixtureConfig(
        root, build, Path(sys.executable), pg / "lib/postgresql/14/bin",
        base / "run", head, {name: file_digest(root / name) for name in pinned},
        {role: file_digest(build / name) for role, name in paths.items()}, ports,
        pg_share=pg / "share/postgresql/14",
        pg_lib=pg / "lib/x86_64-linux-gnu",
        capacity_environment={"ARENA_TRANSPORT_LEASE_MS": "5000", "ARENA_ROOM_MOVEMENT_PERCENT": "0"},
        startup_timeout=25, max_run_seconds=120, input_mux_enabled=True,
    )
    protocol = Protocol(build / paths["descriptor"])
    response = protocol.message("arena.protocol.RoomSnapshotResponse")
    input_request = protocol.message("arena.protocol.RoomInputRequest")
    input_response = protocol.message("arena.protocol.RoomInputResponse")
    join_match = protocol.message("arena.protocol.MatchJoinRequest")
    match_joined = protocol.message("arena.protocol.MatchJoinResponse")
    check_match = protocol.message("arena.protocol.MatchStatusRequest")
    match_state = protocol.message("arena.protocol.MatchStatusResponse")
    control_path = "http://127.0.0.1:{}/health/config".format(ports["lobby-health"])
    samples, histories = {}, {}
    peers = []

    def connect(fixture, index):
        peer = Peer((ports["gateway"], False))
        peers.append(peer)
        account = fixture.seed.accounts[index]
        signed_in = parse(peer.rpc(10, text(1, account.account_name.encode()) +
                                    text(2, fixture.seed.password.encode()), 11))
        assert scalar(signed_in, 1) == 1
        return peer

    def snapshot(peer):
        return response.FromString(peer.rpc(52, b"", 53)).state

    def join(peer, number, wanted):
        peer.join(number)
        state = snapshot(peer)
        assert state.room_id == number and state.movement_burst == wanted and len(state.players) == 1
        assert state.checksum_version == (2 if wanted else 1)
        histories[str(number)] = {"burst": wanted, "incarnation": state.incarnation}
        return state

    def movement(peer, room, sequence, expected=1):
        payload = input_request(actor_incarnation=room.incarnation,
                                membership_epoch=room.players[0].member_epoch, seq=sequence, dx=1)
        result = input_response.FromString(peer.rpc(50, payload.SerializeToString(), 51))
        assert result.result == expected, (sequence, result.result, expected)
        return result.state

    def publish(fixture, version, percent):
        started = time.monotonic_ns()
        fixture.write_rules(version, percent)
        validated = ConfigSnapshot.read(protocol, fixture.rollout)
        assert validated.version == version and validated.room_movement_percent == percent
        fixture._signal(fixture.launcher, signal.SIGHUP)

        def ready():
            with urllib.request.urlopen(control_path, timeout=2) as response:
                state = json.load(response)
            return int(state["config_version"]) == version and state["ready"]

        fixture._until(ready, 10, "Lobby configuration publication")
        samples[str(version)] = {"percent": percent, "published_ms": (time.monotonic_ns() - started) / 1e6,
                                 "digest": file_digest(fixture.rollout)}
        return started

    with RolloutFixture(config) as fixture:
        try:
            original, selected, unselected, broad, after = (connect(fixture, i) for i in range(5))
            control_room = join(original, 86, 0)
            start = publish(fixture, 2, 50)
            active = join(selected, 87, 7)
            join(unselected, 88, 0)
            samples["2"]["rooms_observed_ms"] = (time.monotonic_ns() - start) / 1e6
            assert movement(selected, active, 1).players[0].last_seq == 1
            assert movement(selected, active, 1, 2).players[0].last_seq == 1

            start = publish(fixture, 3, 100)
            join(broad, 89, 7)
            first, second = connect(fixture, 5), connect(fixture, 6)
            tickets = []
            for key, peer in enumerate((first, second), 1):
                reply = peer.rpc(40, join_match(join_key=key).SerializeToString(), 41)
                tickets.append(match_joined.FromString(reply).state.ticket_id)
            assert all(tickets)
            paired = []
            def assigned():
                paired[:] = [
                    match_state.FromString(peer.rpc(
                        44, check_match(ticket_id=ticket).SerializeToString(), 45
                    )).state for peer, ticket in zip((first, second), tickets)
                ]
                return all(state.state == 3 and state.room_id for state in paired)
            fixture._until(assigned, 8, "matched room allocation")
            assert paired[0].room_id == paired[1].room_id
            managed = snapshot(first)
            assert managed.room_id == paired[0].room_id and managed.movement_burst == 7
            assert managed.checksum_version == 2 and len(managed.players) == 2
            histories["managed"] = {"burst": 7, "incarnation": managed.incarnation}
            samples["3"]["rooms_observed_ms"] = (time.monotonic_ns() - start) / 1e6
            start = publish(fixture, 4, 0)
            join(after, 90, 0)
            samples["4"]["rooms_observed_ms"] = (time.monotonic_ns() - start) / 1e6

            kept = movement(selected, active, 2)
            assert kept.movement_burst == 7 and kept.players[0].last_seq == 2
            old = movement(original, control_room, 1)
            assert old.movement_burst == 0 and old.players[0].last_seq == 1
            fixture.snapshot()
        finally:
            for peer in peers:
                peer.close()

    assert fixture.closed and not fixture.attestation_failed and len(fixture.roles) == 6
    assert max(times["rooms_observed_ms"] for times in samples.values()) < 60_000
    summary = dict(commit=head, services=len(fixture.roles), graceful=True, rollouts=samples,
                   rooms=histories, old_room_continues=True, enabled_room_stays_pinned=True)
    path = root / ".cache/normal-check/day56-movement-rollout-smoke.json"
    path.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    run()

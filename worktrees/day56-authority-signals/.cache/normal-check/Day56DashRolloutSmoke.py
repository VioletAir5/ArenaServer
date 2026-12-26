"""Verify skill rollout and authoritative spend with the real local six-role launcher."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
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
        expected = self.runtime_document | {"version": str(version), "roomMovementPercent": 100,
                                            "roomDashPercent": percent}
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
        capacity_environment={"ARENA_TRANSPORT_LEASE_MS": "10000", "ARENA_BATTLE_TICKS": "160",
                              "ARENA_ROOM_MOVEMENT_PERCENT": "0", "ARENA_ROOM_DASH_PERCENT": "0"},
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
    ready_request = protocol.message("arena.protocol.RoomReadyRequest")
    room_status = protocol.message("arena.protocol.RoomStatusResponse")
    control_path = "http://127.0.0.1:{}/health/config".format(ports["lobby-health"])
    gateway_path = "http://127.0.0.1:{}/health/ready".format(ports["gateway-health"])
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

    def pair(fixture, start, label, enabled):
        participants = [connect(fixture, start), connect(fixture, start + 1)]
        tickets = []
        for key, peer in enumerate(participants, 1):
            reply = peer.rpc(40, join_match(join_key=key).SerializeToString(), 41)
            tickets.append(match_joined.FromString(reply).state.ticket_id)
        assert all(tickets)
        paired = []

        def assigned():
            paired[:] = [
                match_state.FromString(peer.rpc(
                    44, check_match(ticket_id=ticket).SerializeToString(), 45
                )).state for peer, ticket in zip(participants, tickets)
            ]
            return all(state.state == 3 and state.room_id for state in paired)

        fixture._until(assigned, 8, "matched room allocation")
        assert paired[0].room_id == paired[1].room_id
        state = snapshot(participants[0])
        assert state.room_id == paired[0].room_id and len(state.players) == 2
        assert state.dash_enabled == enabled and state.movement_burst == (8 if enabled else 7)
        assert state.checksum_version == (3 if enabled else 2)
        histories[label] = {"dash": enabled, "incarnation": state.incarnation,
                            "version": state.checksum_version, "burst": state.movement_burst}
        identities = [fixture.seed.accounts[i].player_id for i in (start, start + 1)]
        return participants, identities, state

    def player(state, identity):
        return next(entry for entry in state.players if entry.player_id == identity)

    def begin(fixture, assigned):
        participants, identities, state = assigned
        for peer, identity in zip(participants, identities):
            payload = ready_request(ready=True, actor_incarnation=state.incarnation,
                                    membership_epoch=player(state, identity).member_epoch)
            peer.rpc(54, payload.SerializeToString(), 55)

        def playing():
            reply = room_status.FromString(participants[0].rpc(56, b"", 57))
            return reply.state.phase == 3

        fixture._until(playing, 3, "both players ready")
        return participants[0], identities[0], snapshot(participants[0])

    def movement(peer, state, identity, sequence, expected=1, *, dash=True):
        payload = input_request(actor_incarnation=state.incarnation,
                                membership_epoch=player(state, identity).member_epoch,
                                seq=sequence, dx=1, dash=dash)
        result = input_response.FromString(peer.rpc(50, payload.SerializeToString(), 51))
        assert result.result == expected, (sequence, result.result, expected)
        return result.state

    def publish(fixture, version, percent):
        started = time.monotonic_ns()
        fixture.write_rules(version, percent)
        validated = ConfigSnapshot.read(protocol, fixture.rollout)
        assert validated.version == version and validated.room_dash_percent == percent
        assert validated.room_movement_percent == 100
        fixture._signal(fixture.launcher, signal.SIGHUP)

        def ready():
            with urllib.request.urlopen(control_path, timeout=2) as response:
                state = json.load(response)
            return int(state["config_version"]) == version and state["ready"]

        fixture._until(ready, 10, "Lobby configuration publication")

        def gateway_ready():
            try:
                with urllib.request.urlopen(gateway_path, timeout=2) as response:
                    return json.load(response)["ready"]
            except urllib.error.HTTPError as error:
                if error.code == 503:
                    return False
                raise

        fixture._until(gateway_ready, 5, "Gateway readiness after supervised reload")
        samples[str(version)] = {"percent": percent, "published_ms": (time.monotonic_ns() - started) / 1e6,
                                 "digest": file_digest(fixture.rollout)}
        return started

    with RolloutFixture(config) as fixture:
        try:
            pair(fixture, 0, "initial", False)
            start = publish(fixture, 2, 50)
            selected = pair(fixture, 2, "canary_selected", True)
            pair(fixture, 4, "canary_control", False)
            samples["2"]["rooms_observed_ms"] = (time.monotonic_ns() - start) / 1e6
            peer, identity, playing_before_rollout = begin(fixture, selected)
            start = publish(fixture, 3, 100)
            pair(fixture, 6, "broad", True)
            samples["3"]["rooms_observed_ms"] = (time.monotonic_ns() - start) / 1e6
            start = publish(fixture, 4, 0)
            rolled_back = pair(fixture, 8, "rolled_back", False)
            samples["4"]["rooms_observed_ms"] = (time.monotonic_ns() - start) / 1e6

            disabled_peer, disabled_identity, disabled_state = begin(fixture, rolled_back)
            disabled = input_request(actor_incarnation=disabled_state.incarnation,
                                     membership_epoch=player(disabled_state, disabled_identity).member_epoch,
                                     seq=1, dx=1, dash=True)
            disabled_peer.rpc(50, disabled.SerializeToString(), error=2001)
            untouched = player(snapshot(disabled_peer), disabled_identity)
            assert untouched.dash_uses == untouched.last_seq == untouched.x == 0

            state = snapshot(peer)
            assert state.dash_enabled and state.tick > playing_before_rollout.tick
            if state.tick < player(state, identity).movement_tick + 2:
                time.sleep(.15)
            one = movement(peer, state, identity, 1)
            cast = player(one, identity)
            assert cast.dash_uses == 1 and cast.last_dash_tick == one.tick and cast.x == 2
            assert player(movement(peer, state, identity, 1, 2), identity) == cast
            assert player(movement(peer, state, identity, 2, 9), identity) == cast

            def wait_cooldown(previous):
                expiry = player(previous, identity).last_dash_tick + 20
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    time.sleep(.08)
                    if snapshot(peer).tick >= expiry:
                        return
                raise AssertionError("cooldown tick did not advance")

            wait_cooldown(one)
            two = movement(peer, state, identity, 2)
            assert player(two, identity).dash_uses == 2
            wait_cooldown(two)
            three = movement(peer, state, identity, 3)
            spent = player(three, identity)
            assert spent.dash_uses == 3 and spent.x == 6 and spent.last_seq == 3
            assert player(movement(peer, state, identity, 4, 10), identity) == spent
            ordinary = movement(peer, state, identity, 4, dash=False)
            assert player(ordinary, identity).dash_uses == 3 and player(ordinary, identity).x == 7

            metrics_uri = control_path.replace("/health/config", "/metrics")
            with urllib.request.urlopen(metrics_uri, timeout=2) as response:
                prometheus = response.read(16 * 1024).decode("ascii")
            for reason in ("dash_cooldown", "dash_depleted"):
                line = 'arena_room_input_signals_total{service="lobby",reason="%s"} 1' % reason
                assert line in prometheus.splitlines()
            fixture.snapshot()
        finally:
            for peer in peers:
                peer.close()

    assert fixture.closed and not fixture.attestation_failed and len(fixture.roles) == 6
    assert max(times["rooms_observed_ms"] for times in samples.values()) < 60_000
    summary = dict(commit=head, services=len(fixture.roles), graceful=True, rollouts=samples,
                   rooms=histories, enabled_room_stays_pinned=True, accepted_dashes=3,
                   exact_duplicate_spends=0, cooldown_rejections=1, depleted_rejections=1,
                   disabled_skill_rejections=1,
                   final_position_x=7, final_dash_uses=3, exact_prometheus_reasons=2)
    path = root / ".cache/normal-check/day56-dash-rollout-smoke.json"
    path.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    run()

"""Check typed retry results and the actual local Lobby Prometheus route."""
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.request

root = Path.cwd()
main = root.parents[2]
previous = root.parent / "day53-chat"
for directory in ("lobby", "auth", "gateway/net"):
    sys.path.insert(0, str(root / "tests" / directory))
from OnlinePresenceIntegrationTest import Peer, parse, scalar, text
from PublicProcessFixture import FixtureConfig, PublicProcessFixture, ROLES, file_digest
from shared.runtime.protocol import Protocol


class MetricsFixture(PublicProcessFixture):
    def _launcher_environment(self):
        return super()._launcher_environment() | {"ARENA_METRICS": "1"}


def git(*args, worktree=root):
    return subprocess.check_output(("git", *args), cwd=worktree, text=True).strip()


def run():
    head = git("rev-parse", "HEAD")
    old = git("rev-parse", "HEAD", worktree=previous)
    assert not git("diff", "--name-only", old, head, "--", "services/auth", "services/gateway", "shared", "domain")
    base = Path(tempfile.mkdtemp(prefix="d56-", dir=main / ".cache"))
    build = base / "build"
    exact_build = root / ".cache/authority-check"
    previous_build = previous / ".cache/day53-normal"
    paths = {
        "auth": "services/auth/ArenaAuth", "lobby": "services/lobby/ArenaLobby",
        "gateway": "services/gateway/app/ArenaServer",
        "room": "services/room/worker/ArenaRoom", "descriptor": "shared/generated/rpc.desc",
    }
    for role, name in paths.items():
        target = build / name
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copy2((previous_build if role in ("auth", "gateway") else exact_build) / name, target)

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

    postgres = main / ".cache/postgresql14/root/usr"
    changed = git("diff", "--name-only", "HEAD^", "HEAD").splitlines()
    pinned = (*changed, "tools/runtime/RunServices.py", "shared/proto/envelope.proto")
    config = FixtureConfig(
        root, build, Path(sys.executable), postgres / "lib/postgresql/14/bin",
        base / "run", head, {name: file_digest(root / name) for name in pinned},
        {role: file_digest(build / name) for role, name in paths.items()}, ports,
        pg_share=postgres / "share/postgresql/14",
        pg_lib=postgres / "lib/x86_64-linux-gnu", startup_timeout=25, max_run_seconds=120,
        input_mux_enabled=True,
    )
    protocol = Protocol(build / paths["descriptor"])
    snapshot_reply = protocol.message("arena.protocol.RoomSnapshotResponse")
    outcome_reply = protocol.message("arena.protocol.RoomInputResponse")
    request = protocol.message("arena.protocol.RoomInputRequest")

    with MetricsFixture(config) as fixture:
        peer = Peer((ports["gateway"], False))
        try:
            account = fixture.seed.accounts[0]
            signed_in = parse(peer.rpc(10, text(1, account.account_name.encode()) +
                                        text(2, fixture.seed.password.encode()), 11))
            assert scalar(signed_in, 1) == 1
            peer.join(86)
            initial = snapshot_reply.FromString(peer.rpc(52, b"", 53)).state
            assert len(initial.players) == 1 and initial.incarnation and initial.players[0].member_epoch

            def move(sequence, expected):
                payload = request(actor_incarnation=initial.incarnation,
                                  membership_epoch=initial.players[0].member_epoch, seq=sequence, dx=1)
                response = outcome_reply.FromString(peer.rpc(50, payload.SerializeToString(), 51))
                assert response.result == expected, (sequence, response.result)
                return response.state.players[0]

            first = move(1, 1)
            waiting = move(3, 3)
            assert waiting.x == first.x and waiting.last_seq == 1
            move(2, 1)
            final = move(3, 1)
            duplicate = move(3, 2)
            assert final.x == initial.players[0].x + 3 and final == duplicate
            metrics_url = "http://127.0.0.1:{}/metrics".format(ports["lobby-health"])
            with urllib.request.urlopen(metrics_url, timeout=3) as scraped:
                samples = scraped.read(16 * 1024).decode("ascii")
            actual = {}
            prefix = 'arena_room_input_signals_total{service="lobby",reason="'
            for line in samples.splitlines():
                if line.startswith(prefix):
                    reason, value = line[len(prefix):].split('"} ')
                    actual[reason] = int(value)
            assert actual == {"direction_bounds": 0, "empty_sequence": 0, "sequence_conflict": 0,
                              "sequence_gap": 1, "sequence_stale": 0}, actual
            fixture.snapshot()
        finally:
            peer.close()
    assert fixture.closed and not fixture.attestation_failed and len(fixture.roles) == 6
    summary = dict(commit=head, services=len(fixture.roles), graceful=True, input_mux_enabled=True,
                   applied=3, exact_duplicates=1, gaps_retried=1, metrics=actual)
    out = root / ".cache/normal-check/day56-production-smoke.json"
    out.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    run()

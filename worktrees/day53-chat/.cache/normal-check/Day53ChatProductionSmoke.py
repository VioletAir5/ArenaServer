"""Exercise the public chat routes and collect their real typed audit output."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading

root = Path.cwd()
build = root / ".cache/day53-normal"
main = root.parents[2]
for part in ("lobby", "room", "auth", "gateway/net"):
    sys.path.insert(0, str(root / "tests" / part))

from OnlinePresenceIntegrationTest import Peer, parse, scalar, text
from PublicProcessFixture import FixtureConfig, PublicProcessFixture, ROLES, file_digest
from RoomIntegrationTest import unsigned_field

repo_paths = {"auth": "services/auth/ArenaAuth", "lobby": "services/lobby/ArenaLobby",
              "gateway": "services/gateway/app/ArenaServer", "room": "services/room/worker/ArenaRoom",
              "descriptor": "shared/generated/rpc.desc"}
base = Path(tempfile.mkdtemp(prefix="d53-", dir=main / ".cache"))
out = root / ".cache/normal-check"
key = secrets.token_hex(32)
socket_path = base / "audit.sock"


class AuditFixture(PublicProcessFixture):
    def _launcher_environment(self):
        env = super()._launcher_environment()
        env["ARENA_STRUCTURED_LOG_SOCKET"] = str(socket_path)
        env["ARENA_STRUCTURED_LOG_PLAYER_KEY"] = key
        return env


ports = {}
sockets = []
try:
    for role in (*ROLES, *(r + "-health" for r in ROLES), "gateway-ws"):
        reserve = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sockets.append(reserve)
        reserve.bind(("127.0.0.1", 0))
        ports[role] = reserve.getsockname()[1]
finally:
    for reserve in sockets:
        reserve.close()

postgres = main / ".cache/postgresql14/root/usr"
head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
pinned = ("tools/runtime/RunServices.py", "shared/proto/envelope.proto",
          "services/lobby/src/RoomChat.cpp", "services/lobby/src/LobbyService.cpp",
          "services/lobby/app/main.cpp", "services/gateway/src/net/RemoteLobbyRoutes.cpp",
          "shared/src/logging/StructuredLog.cpp", "shared/src/protocol/EnvelopeCodec.cpp")
config = FixtureConfig(root, build, Path(sys.executable), postgres / "lib/postgresql/14/bin",
                       base / "run", head, {n: file_digest(root / n) for n in pinned},
                       {n: file_digest(build / value) for n, value in repo_paths.items()}, ports,
                       pg_share=postgres / "share/postgresql/14",
                       pg_lib=postgres / "lib/x86_64-linux-gnu", startup_timeout=25, max_run_seconds=120)
body = ("day53-private-chat-" + secrets.token_hex(10)).encode()
captured = []
finished = threading.Event()
audit_listener = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
audit_listener.bind(str(socket_path))
audit_listener.settimeout(.1)

def collect():
    while not finished.is_set():
        try:
            captured.append(audit_listener.recv(8192))
        except socket.timeout:
            continue

worker = threading.Thread(target=collect)
worker.start()
outcomes = {}
peers = []
try:
    with AuditFixture(config) as fixture:
        try:
            for i, name in enumerate(("sender", "recipient", "outsider")):
                peer = Peer((ports["gateway-ws"] if i == 1 else ports["gateway"], i == 1))
                peers.append(peer)
                seed = fixture.seed.accounts[i]
                response = parse(peer.rpc(10, text(1, seed.account_name.encode()) +
                                          text(2, fixture.seed.password.encode()), 11))
                assert scalar(response, 1) == 1 and scalar(response, 4) == i + 1, name
                peer.rpc(30, unsigned_field(1, 77 if i < 2 else 78), 31)

            def send(name, target, outcome):
                response = parse(peers[0].rpc(60, target + text(3, body), 61))
                event = scalar(response, 2)
                assert scalar(response, 1) == outcome and event > 0, (name, outcome)
                outcomes[event] = outcome
                return event

            direct = send("direct", unsigned_field(2, 2), 1)
            channel = send("room", unsigned_field(1, 1), 1)
            send("outside", unsigned_field(2, 3), 4)
            received = [parse(row) for row in parse(peers[1].rpc(62, b"", 63)).get(1, [])]
            assert [scalar(row, 1) for row in received] == [direct, channel]
            assert [scalar(row, 5) for row in received] == [body, body]
            assert scalar(received[0], 4) == 2 and scalar(received[1], 3) == 77
            assert not parse(peers[1].rpc(62, b"", 63))
            assert not parse(peers[2].rpc(62, b"", 63))
            health = fixture.snapshot()
        finally:
            for peer in peers:
                peer.close()
finally:
    finished.set()
    worker.join()
    audit_listener.close()

assert all(body not in raw for raw in captured)
logs = [path for path in (config.root / "logs").iterdir() if path.is_file()]
assert all(body not in path.read_bytes() for path in logs)
records = [event for raw in captured for event in [json.loads(raw)]
           if event.get("event") == "chat_audit"]
assert len(records) == 3
assert {event["chat_event_id"]: event["chat_outcome"] for event in records} == outcomes
assert all(event["service"] == "lobby" and len(event["player_hash"]) == 64 for event in records)
assert len({event["trace_id"] for event in records}) == 3
assert sum(event["chat_scope"] == "room" and event["chat_room_id"] == 77 for event in records) == 1
assert sum(event["chat_scope"] == "direct" and len(event["chat_recipient_hash"]) == 64 for event in records) == 2
summary = dict(commit=head, public_transports=["tcp", "websocket"], service_count=len(fixture.roles),
               graceful=fixture.closed and not fixture.attestation_failed, send_attempts=3,
               accepted=2, outside_room_rejected=1, exact_deliveries=2,
               audit_matched=len(records), structured_datagrams=len(captured),
               service_log_files_scanned=len(logs), plaintext_leaks=0, fixture_path=str(config.root))
assert summary["graceful"] and summary["service_count"] == 6
(out / "chat-production-smoke.json").write_text(json.dumps(summary, indent=2) + "\n")
print(json.dumps(summary))

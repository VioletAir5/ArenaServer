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
import time
import math
from concurrent.futures import ThreadPoolExecutor

root = Path.cwd()
build = root / ".cache/day53-normal"
main = root.parents[2]
for part in ("lobby", "room", "auth", "gateway/net"):
    sys.path.insert(0, str(root / "tests" / part))

from OnlinePresenceIntegrationTest import Peer, parse, scalar, text
from PublicProcessFixture import FixtureConfig, PublicProcessFixture, ROLES, file_digest
from PublicCohort import PublicPeer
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
                       pg_lib=postgres / "lib/x86_64-linux-gnu", startup_timeout=25, max_run_seconds=350,
                       capacity_environment={"ARENA_MAX_CONNECTIONS": "1200",
                                             "ARENA_MAX_CONNECTIONS_PER_IP": "1200",
                                             "ARENA_TRANSPORT_LEASE_MS": "15000",
                                             "ARENA_LOBBY_HEARTBEAT_INTERVAL_MS": "500",
                                             "ARENA_LOBBY_HEARTBEAT_MAX_INFLIGHT": "8",
                                             "ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS": "8"},
                       public_measurement_logs=True)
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
count = 1000
per_room = 40
start_room = 1000
offered_per_sec = 50
peers = [None] * count
peer_lock = threading.Lock()
keepalive_stop = threading.Event()
keepalive_errors = []

def keep_peers_live():
    cursor = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        while not keepalive_stop.wait(.25):
            with peer_lock:
                batch = [peer for peer in peers if peer is not None and peer.initialized]
            if not batch:
                continue
            selected = [batch[(cursor + i) % len(batch)] for i in range(min(32, len(batch)))]
            cursor += len(selected)
            for pending in [pool.submit(peer.ping_if_idle, cursor) for peer in selected]:
                try:
                    pending.result()
                except Exception as e:
                    keepalive_errors.append(type(e).__name__)

def prepare_peer(index, fixture):
    def register(value):
        with peer_lock:
            peers[index] = value
    peer = PublicPeer(ports["gateway"], register)
    seed = fixture.seed.accounts[index]
    reply = parse(peer.rpc(10, text(1, seed.account_name.encode()) +
                          text(2, fixture.seed.password.encode()), 11))
    assert scalar(reply, 1) == 1 and scalar(reply, 4) == seed.player_id
    peer.rpc(30, unsigned_field(1, start_room + index // per_room), 31)

def chat(index):
    target = index - index % per_room + (index + 1) % per_room
    try:
        before = time.monotonic_ns()
        reply = parse(peers[index].rpc(60, unsigned_field(2, target + 1) + text(3, body), 61))
        elapsed = time.monotonic_ns() - before
        event = scalar(reply, 2)
        outcome = scalar(reply, 1)
        if outcome != 1 or not event:
            return (index, event, outcome, elapsed, False, "rejected")
        received = [parse(row) for row in parse(peers[target].rpc(62, b"", 63)).get(1, [])]
        good = (len(received) == 1 and scalar(received[0], 1) == event and
                scalar(received[0], 2) == index + 1 and scalar(received[0], 4) == target + 1 and
                scalar(received[0], 5) == body)
        return (index, event, outcome, elapsed, good, None if good else "delivery")
    except Exception as e:
        return (index, 0, 0, 0, False, type(e).__name__)

maintenance = threading.Thread(target=keep_peers_live)
results = []
stage = "initialize"
setup_errors = []
try:
    with AuditFixture(config) as fixture:
        try:
            maintenance.start()
            stage = "setup"
            started_setup = time.monotonic()
            with ThreadPoolExecutor(max_workers=6) as pool:
                leaders = list(range(0, count, per_room))
                rest = [i for i in range(count) if i not in leaders]
                for indices in (leaders, rest):
                    for index, future in [(i, pool.submit(prepare_peer, i, fixture)) for i in indices]:
                        try:
                            future.result()
                        except Exception as e:
                            setup_errors.append((index, type(e).__name__))
            setup_seconds = time.monotonic() - started_setup
            print(json.dumps(dict(stage=stage, setup_seconds=setup_seconds, setup_errors=len(setup_errors))), flush=True)
            if setup_errors:
                raise RuntimeError("normal account setup incomplete")

            stage = "chat"
            planned = time.monotonic()
            with ThreadPoolExecutor(max_workers=16) as pool:
                futures = []
                for index in range(count):
                    due = planned + index / offered_per_sec
                    time.sleep(max(0, due - time.monotonic()))
                    futures.append(pool.submit(chat, index))
                results = [future.result() for future in futures]
            stage = "collect"
            fixture.snapshot()
        finally:
            keepalive_stop.set()
            if maintenance.ident is not None:
                maintenance.join()
            for peer in peers:
                if peer is not None:
                    peer.close()
except BaseException:
    (out / "chat-production-scale-incomplete.json").write_text(json.dumps(
        dict(stage=stage, setup_errors=setup_errors, fixture_path=str(config.root),
             sender_results=len(results), keepalive_errors=keepalive_errors), indent=2) + "\n")
    raise
finally:
    finished.set()
    worker.join()
    audit_listener.close()

records = [event for raw in captured for event in [json.loads(raw)]
           if event.get("event") == "chat_audit"]
latencies = sorted(row[3] for row in results if row[4])
p99 = latencies[math.ceil(.99 * len(latencies)) - 1] if latencies else None
logged = {event["chat_event_id"]: event["chat_outcome"] for event in records}
expected = {row[1]: row[2] for row in results if row[1]}
logs = [path for path in (config.root / "logs").iterdir() if path.is_file()]
leaks = sum(body in raw for raw in captured) + sum(body in path.read_bytes() for path in logs)
summary = dict(commit=head, normal_only=True, accounts=count, offered_per_sec=offered_per_sec,
               rooms=count // per_room, setup_seconds=setup_seconds,
               profile=dict(bootstrap_workers=6, transport_lease_ms=15000, heartbeat_interval_ms=500,
                            heartbeat_connections=8, gateway_connections=1200, gateway_per_ip=1200),
               accepted=sum(row[2] == 1 for row in results),
               exact_deliveries=len(latencies), success_rate=len(latencies) / count,
               chat_send_rtt_p99_ns=p99, audit_records=len(records), audit_matches=len(set(logged.items()) & set(expected.items())),
               structured_datagrams=len(captured), plaintext_leaks=leaks, keepalive_errors=keepalive_errors,
               errors=[row for row in results if not row[4]], fixture_path=str(config.root),
               graceful=fixture.closed and not fixture.attestation_failed)
summary["passed"] = (summary["success_rate"] >= .999 and p99 is not None and p99 <= 100_000_000 and
                     len(records) == len(expected) and logged == expected and
                     not leaks and not keepalive_errors and summary["graceful"])
(out / "chat-production-scale.json").write_text(json.dumps(summary, indent=2) + "\n")
print(json.dumps({k: v for k, v in summary.items() if k != "errors"}))
raise SystemExit(0 if summary["passed"] else 1)

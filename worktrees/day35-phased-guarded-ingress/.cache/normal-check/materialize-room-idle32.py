from contextlib import ExitStack, closing
from pathlib import Path
import hashlib
import json
import secrets
import socket
import subprocess
import sys
import time

out = Path(__file__).resolve().parent
source = out.parents[1]
repo = source.parents[2]
prior = source.parent / "day35-durable-capacity" / ".cache/normal-check"
old = json.loads((prior / "public-candidate.json").read_text())
old_spec = json.loads(Path(old["spec"]).read_text())
pointer = json.loads((out / "latest-release.json").read_text())

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def git(*args):
    return subprocess.check_output(["git", *args], cwd=source, text=True).strip()

assert not git("status", "--porcelain")
head = git("rev-parse", "HEAD")
assert sha(pointer["evidence"]) == pointer["sha256"]
release = json.loads(Path(pointer["evidence"]).read_text())
assert release["source_commit"] == head and release["normal_test_total"] >= 23
build = Path(release["view"]).resolve()
assert all(sha(build / f) == h for f, h in release["ELFs"].items())
nonce = secrets.token_hex(16)
root = repo / ".cache" / ("d35-phased-" + nonce[:10])
assert not root.exists()
out_root = out / ("full-normal-phased-" + str(time.time_ns()) + "-" + nonce[:10])
out_root.mkdir()

port_names = sorted(old_spec["fixture"]["ports"])
with ExitStack() as stack:
    ports = {}
    for name in (*port_names, "operations"):
        owned = stack.enter_context(closing(socket.socket()))
        owned.bind(("127.0.0.1", 0))
        ports[name] = owned.getsockname()[1]
operations = ports.pop("operations")

fixture = old_spec["fixture"]
producer = old_spec["producer"]
for row in (fixture, producer):
    row.update(repository=str(source), root=str(root),
               source_pins={name: sha(source / name) for name in row["source_pins"]})
additional = {
    "services/lobby/app/RoomInputMultiplexListener.h",
    "shared/include/rpc/MultiplexedClient.h",
    "shared/include/rpc/MultiplexedServer.h",
    "shared/src/rpc/MultiplexFrame.h",
    "services/gateway/include/net/RoomInputLog.h",
    "services/gateway/src/net/RoomInputLog.cpp",
    "tests/lobby/PublicCohortTest.py",

}
for name in additional:
    producer["source_pins"][name] = sha(source / name)
source_pin = hashlib.sha256(json.dumps(
    {"source_commit": head, "sources": producer["source_pins"], "artifacts": release["ELFs"]},
    sort_keys=True, separators=(",", ":")).encode()).hexdigest()
fixture.update(build=str(build), source_commit=head, ports=ports, artifact_pins={
    "auth": release["ELFs"]["services/auth/ArenaAuth"],
    "descriptor": release["ELFs"]["shared/generated/rpc.desc"],
    "gateway": release["ELFs"]["services/gateway/app/ArenaServer"],
    "lobby": release["ELFs"]["services/lobby/ArenaLobby"],
    "room": release["ELFs"]["services/room/worker/ArenaRoom"],
})
capacity = fixture["capacity_environment"]
assert capacity["ARENA_ROOM_RPC_IDLE_CONNECTIONS"] == "1"
capacity["ARENA_ROOM_RPC_IDLE_CONNECTIONS"] = "32"

capacity["ARENA_LOBBY_INPUT_MUX_WINDOW"] = "256"
capacity["ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW"] = "64"
assert capacity["ARENA_ROOM_MAX_INFLIGHT"] == "64"
profiles = json.loads(capacity["ARENA_ROOM_WORKER_PROFILES"])
assert len(profiles) == 2 and all(x["maxInflight"] == 64 for x in profiles)
for profile in profiles:
    profile["maxInflight"] = 128
capacity["ARENA_ROOM_MAX_INFLIGHT"] = "128"
capacity["ARENA_ROOM_WORKER_PROFILES"] = json.dumps(profiles, separators=(",", ":"))

capacity["ARENA_GATEWAY_ROOM_INPUT_LOG_AGGREGATE"] = "1"
capacity["ARENA_AUTH_JWT_LIFETIME_SECONDS"] = str(fixture["max_run_seconds"] + 20)
fixture["observation_environment"].update(
    ARENA_NORMAL_ACK_OPERATIONS_PORT=str(operations),
    ARENA_NORMAL_ACK_REPORT_DIR=str(root / "reports"),
    ARENA_NORMAL_ACK_RUN_NONCE=nonce,
    ARENA_NORMAL_ACK_SOURCE_PIN=source_pin,
)
producer.update(
    nonce=nonce, source_pin=source_pin,
    executable=str(build / "tests/lobby/arena_public_hot_producer"),
    artifact_pin=release["ELFs"]["tests/lobby/arena_public_hot_producer"],
)
old_spec["operations_port"] = operations
spec_path = out_root / "spec.json"
spec_path.write_text(json.dumps(old_spec, sort_keys=True, indent=2) + chr(10))

sys.path.insert(0, str(source / "tests/lobby"))
from PublicFairnessController import RunSpec
from PublicProcessFixture import FixtureConfig
from PublicProducerControl import ProducerConfig
f = dict(fixture)
p = dict(producer)
for option in ("repository", "build", "python", "pg_bin", "root", "pg_share", "pg_lib"):
    if f.get(option) is not None:
        f[option] = Path(f[option])
for option in ("executable", "repository", "root"):
    p[option] = Path(p[option])
p.update(nonce=bytes.fromhex(nonce), source_pin=bytes.fromhex(source_pin))
RunSpec(FixtureConfig(**f), ProducerConfig(**p), operations,
        playing_workers=old_spec["playing_workers"],
        measurement_setup_seconds=old_spec["measurement_setup_seconds"])

runner = out / "run-public-cutoff-fairness.py"
runner.write_bytes((prior / runner.name).read_bytes())
(out_root / "evidence.json").write_text(json.dumps({
    "status": "materialized_not_started", "actual_run": False,
    "source_commit": head, "source_pin": source_pin,
    "nonce": nonce, "root": str(root),
    "release_evidence": pointer["evidence"],
    "release_evidence_sha256": pointer["sha256"],
    "runner_sha256": sha(runner), "spec": str(spec_path), "spec_sha256": sha(spec_path),
    "scope": "Authoritative public W256 workload with matching I256 Room worker profile and hard byte limits",
}, indent=2) + chr(10))
candidate = {"root": str(root), "run": str(out_root), "spec": str(spec_path)}
assert not root.exists()
(out / "public-candidate.json").write_text(json.dumps(candidate, indent=2) + chr(10))
print(json.dumps({**candidate, "source_commit": head, "spec_sha256": sha(spec_path),
                  "total_window": 256, "offer_window": 192, "durable_result_window": 64}))

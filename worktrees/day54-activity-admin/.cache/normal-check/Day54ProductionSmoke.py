"""Normal audit of the real Lobby executable under its production launcher."""
import asyncio
import json
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from google.protobuf import descriptor_pb2

root = Path.cwd()
main = root.parents[2]
sys.path[:0] = [str(root), str(root / "tests/lobby")]
from PublicProcessFixture import FixtureConfig, PublicProcessFixture, ROLES, file_digest
from shared.runtime.protocol import Protocol
from shared.runtime.rpc import Client, CONFLICT, INVALID_ARGUMENT, UNAUTHENTICATED, RpcError

base = Path(tempfile.mkdtemp(prefix="d54-", dir=main / ".cache"))
build = base / "build"
config_check = root / ".cache/configure-check"
previous = root.parent / "day53-chat/.cache/day53-normal"
paths = {"auth": "services/auth/ArenaAuth", "lobby": "services/lobby/ArenaLobby",
         "gateway": "services/gateway/app/ArenaServer", "room": "services/room/worker/ArenaRoom",
         "descriptor": "shared/generated/rpc.desc"}
for name, relative in paths.items():
    target = build / relative
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    shutil.copy2((config_check if name == "lobby" else previous) / relative, target)
private_schema = base / "gm.desc"
subprocess.run(["protoc", "--proto_path=services/lobby/proto", f"--descriptor_set_out={private_schema}",
                "services/lobby/proto/activity_admin.proto"], cwd=root, check=True)
protocol = Protocol(build / paths["descriptor"])
for descriptor in descriptor_pb2.FileDescriptorSet.FromString(private_schema.read_bytes()).file:
    protocol.pool.AddSerializedFile(descriptor.SerializeToString())
Command, Query, Result = (protocol.message("arena.lobby.activity." + name)
                          for name in ("Command", "Query", "Result"))
operator, approver = (secrets.token_hex(32) for _ in range(2))
ports, sockets = {}, []
try:
    for role in (*ROLES, *(r + "-health" for r in ROLES), "gateway-ws", "gm"):
        reserve = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sockets.append(reserve)
        reserve.bind(("127.0.0.1", 0))
        ports[role] = reserve.getsockname()[1]
finally:
    for reserve in sockets:
        reserve.close()
gm_port = ports.pop("gm")
gm_env = dict(ARENA_LOBBY_GM_PORT=str(gm_port), ARENA_LOBBY_GM_OPERATOR_TOKEN=operator,
              ARENA_LOBBY_GM_APPROVER_TOKEN=approver)

class GmFixture(PublicProcessFixture):
    def _launcher_environment(self):
        return super()._launcher_environment() | gm_env

head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, cwd=root).strip()
postgres = main / ".cache/postgresql14/root/usr"
source = ("tools/runtime/RunServices.py", "services/lobby/app/main.cpp",
          "services/lobby/src/ActivityConfig.cpp", "services/lobby/src/ActivityAdmin.cpp",
          "services/lobby/proto/activity_admin.proto")
config = FixtureConfig(root, build, Path(sys.executable), postgres / "lib/postgresql/14/bin",
                       base / "run", head, {name: file_digest(root / name) for name in source},
                       {name: file_digest(build / path) for name, path in paths.items()}, ports,
                       pg_share=postgres / "share/postgresql/14",
                       pg_lib=postgres / "lib/x86_64-linux-gnu", startup_timeout=25, max_run_seconds=120)

def connection(role, token):
    return Client(protocol, "127.0.0.1", gm_port, caller_service=role,
                  target_service="lobby-gm", service_token=token)

async def exercise():
    user, auditor = connection("gm-operator", operator), connection("gm-approver", approver)

    async def invoke(client, method, message, expected=0):
        try:
            raw = await client.call("lobby.activity." + method, message.SerializeToString(), timeout=5)
        except RpcError as error:
            assert error.status == expected, (method, error.status, expected)
            return None
        assert expected == 0, (method, expected)
        return Result.FromString(raw)

    query = Query(activity_id=17)
    assert (await invoke(user, "status", query)).epoch == 1
    publish = Command(id=1, expected_epoch=1)
    publish.publish.schema, publish.publish.version = 1, 2
    now = int(time.time())
    window = publish.publish.windows.add(id=17, start_unix_seconds=now - 10,
                                        end_unix_seconds=now + 300, enabled=True,
                                        reward_units=2, max_grants=10, budget=20)
    await invoke(user, "execute", publish, UNAUTHENTICATED)
    await invoke(user, "approve", publish, UNAUTHENTICATED)
    window.budget = 19
    await invoke(auditor, "approve", publish, INVALID_ARGUMENT)
    window.budget = 20
    await invoke(auditor, "approve", publish)
    window.reward_units = 1
    await invoke(user, "execute", publish, CONFLICT)
    window.reward_units = 2
    start = time.monotonic_ns()
    applied = await invoke(user, "execute", publish)
    publish_ns = time.monotonic_ns() - start
    assert applied.epoch == 2 and applied.version == 2 and not applied.replayed
    assert (await invoke(user, "status", query)).active.id == 17
    for _ in range(100):
        replay = await invoke(user, "execute", publish)
        assert replay.epoch == 2 and replay.version == 2 and replay.replayed
    rollback = Command(id=2, expected_epoch=2, rollback=True)
    await invoke(auditor, "approve", rollback)
    start = time.monotonic_ns()
    restored = await invoke(user, "execute", rollback)
    rollback_ns = time.monotonic_ns() - start
    assert restored.epoch == 3 and restored.version == 1 and not restored.replayed
    assert not (await invoke(user, "status", query)).HasField("active")
    return dict(publish_ns=publish_ns, rollback_ns=rollback_ns, unchanged_replays=100,
                applied_publications=2, role_denials=2, invalid_catalogs_rejected=1,
                changed_command_denials=1)

with GmFixture(config) as fixture:
    selected = [child.role for child in fixture.launcher_plan.specs
                if set(gm_env) & child.environment.keys()]
    assert selected == ["lobby"], selected
    result = asyncio.run(exercise())
    fixture.snapshot()
assert fixture.closed and not fixture.attestation_failed
wal = config.root / "state/lobby/activity-admin/authority.wal"
assert wal.is_file() and wal.stat().st_size > 0
secret_bytes = (operator.encode(), approver.encode())
assert all(secret not in wal.read_bytes() for secret in secret_bytes)
summary = result | dict(commit=head, services=len(fixture.roles), graceful=True,
                        credentials_forwarded_to=selected, fixture_path=str(config.root),
                        activity_journal_bytes=wal.stat().st_size)
assert len(fixture.roles) == 6 and max(result["publish_ns"], result["rollback_ns"]) < 30_000_000_000
(root / ".cache/normal-check/gm-production-smoke.json").write_text(json.dumps(summary, indent=2) + "\n")
print(json.dumps(summary))

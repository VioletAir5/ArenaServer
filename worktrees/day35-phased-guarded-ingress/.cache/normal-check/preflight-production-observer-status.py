from pathlib import Path
import json
import time
import sys

out = Path(__file__).resolve().parent
source = out.parents[1]
sys.path.insert(0, str(source / "tests/lobby"))
from PublicFairnessController import Binding, Operations, command, decode_normal_status, decode_hot_status
from PublicProcessFixture import FixtureConfig, PublicProcessFixture

candidate = json.loads((out / "observer-status-preflight-candidate.json").read_text())
spec = json.loads(Path(candidate["spec"]).read_text())
config = spec["fixture"]
for key in ("repository", "build", "python", "pg_bin", "root", "pg_share", "pg_lib"):
    config[key] = Path(config[key])
fixture_config = FixtureConfig(**config)
fixture = PublicProcessFixture(fixture_config)
ops = None
try:
    fixture.prepare()
    fixture.start()
    lobby = fixture.roles["lobby"]
    producer = spec["producer"]
    binding = Binding(bytes.fromhex(producer["nonce"]), bytes.fromhex(producer["source_pin"]),
                      lobby.pid, lobby.birth)
    from types import SimpleNamespace
    deadline = time.monotonic_ns() + 10_000_000_000
    ops = Operations(SimpleNamespace(fixture=fixture_config, operations_port=spec["operations_port"]),
                     fixture, binding, deadline)
    n = decode_normal_status(ops.call("lobby.normal_ack.status", command(binding, 2), deadline), binding)
    h = decode_hot_status(ops.call("lobby.hot_offer.status", command(binding, 1, hot=True),
                                   deadline), binding)
    assert n.flags & 1 and not n.flags & 2 and not n.start and not n.end
    assert h["flags"] & 1 and not h["flags"] & 2 and not h["start"] and not h["end"]
    result = {"scope": "actual read-only NORMAL/HOT observer status before gameplay",
              "normal_flags": n.flags, "hot_flags": h["flags"], "rpc_status": ops.last_response_status,
              "source_commit":fixture_config.source_commit}
finally:
    if ops is not None:
        ops.close()
    fixture.close()
assert fixture.closed
result["fixture_closed"] = fixture.closed
report = out / "observer-status-production-preflight.json"
report.write_text(json.dumps(result, indent=2) + chr(10))
print(report, json.dumps(result))

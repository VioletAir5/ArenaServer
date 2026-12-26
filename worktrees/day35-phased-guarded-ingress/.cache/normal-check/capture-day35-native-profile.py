from pathlib import Path
import json
import os
import subprocess
import sys
import time

run, fixture, release_root = map(Path, sys.argv[1:4])
late = len(sys.argv) == 5 and sys.argv[4] == "immediate"
state = run / "native-cpu-profile.json"
result = {"mode": "read-only userspace leaf PC sampling", "source": "cpu-clock:u", "hertz": 97}

def put():
    tmp = state.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, indent=2) + chr(10))
    os.replace(tmp, state)

def check_process(role, row, expected):
    proc = Path("/proc", str(row["pid"]))
    fields = (proc / "stat").read_text().split(") ", 1)[1].split()
    if (int(fields[19]) != row["birth"] or int(fields[1]) != row["parent"]
            or int(fields[2]) != row["group"] or int(fields[3]) != row["session"]
            or (proc / "exe").resolve() != expected.resolve()):
        raise RuntimeError("Owned process identity changed: " + role)

def sampler():
    deadline = time.monotonic() + 315
    producer_log = fixture / "logs/public-producer.log"
    while not producer_log.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError("Producer did not reach warmup")
        p = run / "evidence.json"
        try:
            controller = json.loads(p.read_bytes())
        except (FileNotFoundError, json.JSONDecodeError):
            controller = {}
        if controller.get("controller_reaped"):
            raise RuntimeError("Controller reaped before producer reached warmup")
        time.sleep(.25)
    event = time.monotonic_ns()
    # The producer starts before the documented 10s warmup. The
    # closed controller timestamps qualify the retained samples.
    if not late:
        time.sleep(15)
    binding = json.loads((fixture / "binding-2.json").read_bytes())
    spec = json.loads((run / "spec.json").read_bytes())
    assert binding["source_commit"] == spec["fixture"]["source_commit"]
    role_elf = {
        "lobby": "services/lobby/ArenaLobby",
        "gateway": "services/gateway/app/ArenaServer",
        "room-a": "services/room/worker/ArenaRoom",
        "room-b": "services/room/worker/ArenaRoom",
    }
    roles = {role: binding["roles"][role] for role in role_elf}
    for role, row in roles.items():
        check_process(role, row, release_root / role_elf[role])
    result.update(roles=roles, producer_log_seen_ns=event, sample_invoked_ns=time.monotonic_ns())
    put()
    targets = ",".join(str(row["pid"]) for row in roles.values())
    cmd = ["perf", "record", "-q", "--no-buildid-cache", "--clockid", "mono",
           "-e", "cpu-clock:u", "-F", "97", "-p", targets,
           "-o", str(run / "native-cpu-profile.data"), "--", "sleep", "28"]
    with (run / "native-cpu-profile.log").open("wb") as log:
        captured = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=40)
    result.update(sample_finished_ns=time.monotonic_ns(), exit_code=captured.returncode)
    for role, row in roles.items():
        check_process(role, row, release_root / role_elf[role])
    result["status"] = "captured" if captured.returncode == 0 else "sampler-returned-error"

try:
    sampler()
except (OSError, RuntimeError, TimeoutError, subprocess.TimeoutExpired, ValueError) as error:
    result.update(status="failed", detail=str(error))
finally:
    put()

from pathlib import Path
import hashlib
import json
import subprocess
import sys
import time

root = Path.cwd()
out = root / ".cache/normal-check"
main = root.parents[2]
progress = json.loads((main / ".cache/64day-progress.json").read_text())
reference = json.loads(Path(progress["day46_business_baseline"]["live_manifest"]["path"]).read_text())
options = reference["options"]
pins = reference["profile"]["target"]["binaries"]
lobby = root / ".cache/release/services/lobby/ArenaLobby"
descriptor = root / ".cache/release/shared/generated/rpc.desc"
assert lobby.is_file() and descriptor.is_file()
process_run = progress["day48_gateway_request_ownership"]["ab_preparation"]["resumed"]
day48_run = Path(process_run["output_dir"])
runner_pid = process_run["process"]["pid"]
start_ticks = process_run["process"]["start_ticks"]
ticks_per_sec = 100
with Path("/proc/uptime").open() as f:
    uptime = float(f.read().split()[0])
import os
ticks_per_sec = os.sysconf("SC_CLK_TCK")

def stat(pid):
    return Path(f"/proc/{pid}/stat").read_text().rsplit(") ",1)[1].split()

runner = stat(runner_pid)
assert int(runner[19]) == start_ticks and runner[0] != "Z"
warmup = []
for f in Path("/proc").glob("[0-9]*/cmdline"):
    try:
        parts = f.read_bytes().split(b"\0")
        has_client = any(p.endswith(b"/BusinessCohortLoad.py") for p in parts)
        target_path = Path(parts[parts.index(b"--report-dir")+1].decode()) if has_client and b"--report-dir" in parts else None
        if target_path is not None and target_path.name == "warmup" and day48_run in target_path.parents:
            age = uptime - int(stat(f.parent.name)[19]) / ticks_per_sec
            warmup.append((target_path, age))
    except (FileNotFoundError, PermissionError, ProcessLookupError):
        pass
assert len(warmup) == 1 and 0 <= warmup[0][1] < 165, warmup
warmup_path = warmup[0][0]
assert not warmup_path.with_name("measurement").exists()
kinds = {
    "auth": "services/auth/ArenaAuth",
    "room": "services/room/worker/ArenaRoom",
    "gateway": "services/gateway/app/ArenaServer",
}
def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
paths = {kind: Path(pins[name]["path"]) for kind, name in kinds.items()}
for kind, name in kinds.items():
    assert digest(paths[kind]) == pins[name]["sha256"]
stem = sys.argv[1]
report = out / f"{stem}.json"
python = reference["replay_command"][2]
arguments = [*reference["replay_command"][:4], str(root/"tests/shared/clock/RunWithClock.py"),
             "--clock-shim", options["clock_shim"], "--sanitizer-binary", str(lobby), "--",
             python, "-B", str(root/"tests/lobby/RoomSnapshotSyncProcessTest.py"),
             "--lobby", str(lobby), "--descriptor", str(descriptor), "--report", str(report)]
args = (("auth", paths["auth"]), ("room", paths["room"]), ("gateway", paths["gateway"]),
        ("pg-bin", options["pg_bin"]), ("pg-share", options["pg_share"]), ("pg-lib", options["pg_lib"]))
arguments.extend(arg for name,value in args for arg in ("--"+name,str(value)))
before = time.monotonic_ns()
run = subprocess.run(arguments, timeout=65, check=False)
elapsed = time.monotonic_ns() - before
isolated = not warmup_path.with_name("measurement").exists()
proof = dict(day48_runner_pid=runner_pid, warmup=str(warmup_path), warmup_age_at_start_s=warmup[0][1],
             smoke_elapsed_ns=elapsed, finished_before_day48_measurement=isolated,
             baseline_gateway=reference["profile"]["target"]["server_commit"],
             baseline_gateway_sha256=digest(paths["gateway"]), snapshot_lobby_sha256=digest(lobby),
             source_commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
             report=str(report))
(out / f"{stem}-window.json").write_text(json.dumps(proof,indent=2)+"\n")
assert isolated, proof
raise SystemExit(run.returncode)

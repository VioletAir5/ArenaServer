from pathlib import Path
import hashlib
import json
import os
import subprocess
import time

repo = Path.cwd()
out = repo / ".cache/normal-check"
binary = repo / ".cache/release/tests/room/arena_room_aoi_benchmark"
assert binary.is_file()
ledger = json.loads((repo.parents[2] / ".cache/64day-progress.json").read_text())
ab = ledger["day48_gateway_request_ownership"]["ab_preparation"]["resumed"]
runner, run_dir = ab["process"], Path(ab["output_dir"])

def fields(pid):
    return Path(f"/proc/{pid}/stat").read_text().rsplit(") ",1)[1].split()

def current_warmup():
    process = fields(runner["pid"])
    assert process[0] != "Z" and int(process[19]) == runner["start_ticks"]
    with Path("/proc/uptime").open() as f:
        uptime = float(f.read().split()[0])
    for p in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = p.read_bytes().split(b"\0")
            if "--report-dir".encode() not in args or not any(a.endswith(b"/BusinessCohortLoad.py") for a in args):
                continue
            r = Path(args[args.index(b"--report-dir") + 1].decode())
            if r.name != "warmup" or run_dir not in r.parents:
                continue
            if r.with_name("measurement").exists():
                continue
            age = uptime - int(fields(p.parent.name)[19]) / os.sysconf("SC_CLK_TCK")
            if 0 <= age <= 275:
                return r, age
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    return None

end = time.monotonic() + 0
window = current_warmup()
while window is None and time.monotonic() < end:
    time.sleep(2)
    window = current_warmup()
assert window is not None, "no early Day48 warmup appeared in the bounded wait"
path, age = window
print(json.dumps({"warmup": str(path), "age_seconds": age}), flush=True)
started = time.monotonic_ns()
run = subprocess.run(["nice", "-n", "5", str(binary)], capture_output=True, text=True, check=False)
finished = time.monotonic_ns()
(out / "aoi-benchmark-current-stderr.log").write_text(run.stderr)
assert run.returncode == 0, run.stderr
result = json.loads(run.stdout)
result.update(
    measurement_scope="uniform-grid AOI module, 100 ticks, no service transport",
    grid_query_work="O(min(bounding cells, occupied cells) + candidate entities + visible log visible)",
    scan_oracle_work="O(entities^2) per tick for all observers",
    overlapped_day48_warmup=str(path),
    overlapped_day48_measurement=path.with_name("measurement").exists(),
    elapsed_ns=finished-started,
    binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
)
(out / "aoi-benchmark-current.json").write_text(json.dumps(result,indent=2)+"\n")
print(json.dumps(result), flush=True)
assert not result["overlapped_day48_measurement"]

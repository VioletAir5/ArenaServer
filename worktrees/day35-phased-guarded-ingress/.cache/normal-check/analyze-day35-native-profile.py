from collections import Counter
from pathlib import Path
import hashlib
import json
import re
import subprocess
import sys

support = Path(__file__).resolve().parent
pointer = json.loads((support / "public-candidate.json").read_bytes())
run = Path(pointer["run"])
profile = json.loads((run / "native-cpu-profile.json").read_bytes())
evidence = json.loads((run / "evidence.json").read_bytes())
assert profile["status"] == "captured"
assert evidence["controller_reaped"] and evidence["source_commit"] == "10bec26735d2d9262fe4501b26f4d21bfa658d1c"
assert evidence["public_result"]["phases"][-1] == "tail-complete"
phase = evidence["public_result"]["normal_warm_status"]
start, end = phase["start_ns"], phase["end_ns"]
assert end - start == 60_000_000_000
pattern = re.compile(r"^\s*(\d+)/(\d+)\s+(\d+)\.(\d{9}):\s+[0-9a-f]+\s+(.*?)\s+\((.+)\)$")
symbols = {}
role_pids = {row["pid"]: role for role, row in profile["roles"].items()}
samples_per_role = Counter()
unanalyzed = 0
bounds = {}
phase_counts = Counter()
perf_data = run / "native-cpu-profile.data"
script = subprocess.run(
    ["perf", "script", "--ns", "-F", "pid,tid,time,ip,sym,dso", "-i", str(perf_data)],
    text=True, capture_output=True, check=True
)
for line in script.stdout.splitlines():
    if match := pattern.match(line):
        proc, tid, isec, frac = map(int, match.groups()[:4])
        if proc not in role_pids:
            continue
        clock = isec * 1_000_000_000 + frac
        if not start <= clock < phase["tail_ns"]:
            continue
        interval = "short-hot" if clock < end else "tail"
        previous = bounds.get(interval)
        bounds[interval] = ((clock, clock) if previous is None
                            else (min(previous[0],clock),max(previous[1],clock)))
        phase_counts[interval] += 1
        symbol, dso = match.groups()[4:]
        role = role_pids[proc]
        samples_per_role[role] += 1
        symbols.setdefault((interval, role, tid, tid == proc), Counter())[(symbol, Path(dso).name)] += 1
    elif line.strip():
        unanalyzed += 1
assert bounds['tail'][1] - bounds['tail'][0] >= 25_000_000_000
assert bounds['short-hot'][1] - bounds['short-hot'][0] >= 1_000_000_000
assert set(samples_per_role) == set(role_pids.values())

def pin(p):
    return {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}

result = {
    "scope": "Read-only Linux perf cpu-clock userspace leaf samples from the last portion of HOT and the normal tail. Late attach gives insufficient evidence to characterize the full HOT interval. No off-core wait attribution or acceptance claim.",
    "source_commit": evidence["source_commit"],
    "evidence": pin(run / "evidence.json"),
    "profile": pin(run / "native-cpu-profile.json"),
    "perf_data": pin(perf_data),
    "source_window_ns": [start, end],
    "sample_windows_ns": bounds,
    "samples_per_phase": dict(phase_counts),
    "samples_per_role": dict(samples_per_role),
    "unparsed_lines": unanalyzed,
    "system_warnings": script.stderr.splitlines()[:10],
    "threads": [
        {"phase": interval, "role": role, "thread_id": tid, "main": main,
         "samples": counts.total(), "leaf_symbols": [
             {"symbol": sym, "dso": dso, "samples": amount}
             for (sym, dso), amount in counts.most_common(25)
         ]}
        for (interval, role, tid, main), counts in sorted(symbols.items(), key=lambda item: item[1].total(), reverse=True)
    ]
}
dest = run / "native-cpu-profile-analysis.json"
dest.write_text(json.dumps(result, indent=2) + chr(10))
print(pin(dest))
print(result["samples_per_role"])
for row in result["threads"][:13]:
    print(row["phase"], row["role"], row["thread_id"], row["main"], row["samples"])
    for leaf in row["leaf_symbols"][:8]:
        print("   ", leaf["samples"], leaf["dso"], leaf["symbol"][:170])

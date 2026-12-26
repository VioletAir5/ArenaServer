from pathlib import Path
from datetime import datetime, timezone, timedelta
import collections
import hashlib
import json
import statistics
import sys

candidate = json.loads(Path(sys.argv[1]).read_text())
run = Path(candidate["run"])
fixture = Path(candidate["root"])
evidence_path = run / "evidence.json"
raw = evidence_path.read_bytes()
evidence = json.loads(raw)
result = evidence["public_result"]
assert evidence["controller_reaped"] and result["phases"][-1] == "tail-complete"
assert not result["cleanup_errors"]
status = result["normal_warm_status"]
clocks = [status[n + "_ns"] for n in ("warm", "start", "end", "tail")]
assert clocks[2] - clocks[1] == 60_000_000_000
assert clocks[3] - clocks[2] == 30_000_000_000
thread_path = run / "lobby-thread-samples.json"
thread_trace = json.loads(thread_path.read_text())
samples = thread_trace["samples"]
clock_biases = [s["realtime_ns"] - (s["monotonic_before_ns"] + s["monotonic_after_ns"]) // 2
                for s in samples]
bias = int(statistics.median(clock_biases))
assert max(clock_biases) - min(clock_biases) < 5_000_000
warm, start, end, tail = (
    datetime.fromtimestamp((t + bias) / 1e9, timezone.utc).replace(tzinfo=None)
    for t in clocks
)
hot = str(result["hot"][0])
totals = collections.Counter()
rooms = set()
lobby = next((fixture / "logs").glob("lobby-*-0.log"))
with lobby.open() as stream:
    for line in stream:
        if "event=room_tick room_id=" not in line:
            continue
        stamp = datetime.fromisoformat(line[1:24])
        if not warm <= stamp < tail:
            continue
        room = line.split("event=room_tick room_id=", 1)[1].split(" ", 1)[0]
        if room == hot:
            continue
        segment = "warm" if stamp < start else "measurement" if stamp < end else "tail"
        totals[segment] += 1
        if segment == "measurement":
            rooms.add(room)
owner_samples = [r for r in samples if clocks[1] <= r["monotonic_before_ns"]
                 and r["monotonic_after_ns"] <= clocks[2]
                 and str(r["pid"]) in r["threads"]]
assert len(owner_samples) >= 2
first, last = owner_samples[0], owner_samples[-1]
assert first["pid"] == last["pid"] and first["birth"] == last["birth"]
before = first["threads"][str(first["pid"])]
after = last["threads"][str(last["pid"])]
assert before["birth"] == after["birth"]
span = last["monotonic_before_ns"] - first["monotonic_before_ns"]
output = {
    "scope": "Log publication timestamps aligned to the original monotonic window. Counts describe observed publication throughput and include repayment of older tick debt. Binary authority report alone defines eligible final ACKs.",
    "source_commit": evidence["source_commit"],
    "controller_evidence_sha256": hashlib.sha256(raw).hexdigest(),
    "wall_clock_alignment_jitter_ns": max(clock_biases) - min(clock_biases),
    "ordinary_room_publication_events": dict(totals),
    "ordinary_rooms_observed_with_publication": len(rooms),
    "ordinary_publications_per_measurement_second": totals["measurement"] / 60,
    "expected_nominal_ticks_per_second": 20_000,
    "owner_observation_span_ns": span,
    "owner_cpu_ns_delta": after["cpu_ns"] - before["cpu_ns"],
    "owner_cpu_fraction": (after["cpu_ns"] - before["cpu_ns"]) / span,
}
dest = run / "ordinary-tick-publication-clock-audit.json"
dest.write_text(json.dumps(output, indent=2) + "\n")
print(dest, json.dumps(output))

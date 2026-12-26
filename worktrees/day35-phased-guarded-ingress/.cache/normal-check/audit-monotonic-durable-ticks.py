from collections import Counter
from pathlib import Path
from statistics import median
import hashlib
import json
import re
import sys

support = Path(__file__).resolve().parent
source = support.parents[1]
sys.path.insert(0, str(source / "tests/lobby"))
import PublicFairnessController as controller

candidate = json.loads(Path(sys.argv[1]).read_bytes())
run, fixture = Path(candidate["run"]), Path(candidate["root"])
evidence_bytes = (run / "evidence.json").read_bytes()
evidence = json.loads(evidence_bytes)
assert evidence["controller_reaped"] and evidence["controller_birth_remaining"] is None
public = evidence["public_result"]
status = public["normal_warm_status"]
warm, start, end, tail = (status[a + "_ns"] for a in ("warm", "start", "end", "tail"))
assert start - warm == 10_000_000_000
assert end - start == 60_000_000_000
assert tail - end == 30_000_000_000
binding = controller.Binding(
    bytes.fromhex(public["observation_nonce"]),
    bytes.fromhex(public["source_pin"]),
    public["lobby_pid"],
    public["lobby_birth"],
)
report_dir = Path(json.loads(Path(candidate["spec"]).read_bytes())["fixture"]
                  ["observation_environment"]["ARENA_NORMAL_ACK_REPORT_DIR"])
artifact_name = "normal-ack-" + binding.nonce.hex() + ".bin"
raw = controller.read_artifact(report_dir, artifact_name, 215536)
normal = controller.decode_normal_artifact(raw, binding)
cohort = {row[:2]: row for row in normal.rows}
assert set(cohort) == set(map(tuple, public["normal"]))
assert normal.hot == tuple(public["hot"])

# A final observed ordinal is an upper bound on what could have
# completed before T0. The first selected ordinal minus one counts
# the nominal deadlines strictly before T0.
assert not normal.status.errors[0], "collector could not establish ordinal continuity"
lower = [max(0, row[4] - 1 - row[3]) for row in normal.rows if row[4]]
assert len(lower) == 1000
phases = ("formation", "warm", "load", "tail")
counts = Counter({p: 0 for p in phases})
rooms = {p: set() for p in phases}
per_second = Counter()
pattern = re.compile(rb"event=room_tick room_id=([0-9]+) incarnation=([0-9]+) "
                     rb"tick=([0-9]+) checksum=[0-9]+ durable_ack_mono_ns=([0-9]+)")
last_stamp, prior = 0, {}
unmatched, gaps = 0, 0
log = next((fixture / "logs").glob("lobby-*-0.log"))
with log.open("rb") as stream:
    for line in stream:
        if b"event=room_tick room_id=" not in line:
            continue
        match = pattern.search(line)
        if not match:
            unmatched += 1
            continue
        room, incarnation, tick, stamp = map(int, match.groups())
        if (room, incarnation) not in cohort or stamp >= tail:
            continue
        assert last_stamp <= stamp
        last_stamp = stamp
        identity = room, incarnation
        if identity in prior and tick != prior[identity] + 1:
            gaps += 1
        prior[identity] = tick
        index = (stamp >= warm) + (stamp >= start) + (stamp >= end)
        phase = phases[index]
        counts[phase] += 1
        rooms[phase].add(identity)
        per_second[(stamp - start) // 1_000_000_000] += 1
new_format = unmatched == 0 and bool(prior)
if not new_format:
    counts = rooms = per_second = None

timeline = {
    "scope": "Exact monotonic published actor tick counts, distinct from the original due cohort and final qualified ACK percentile.",
    "supported": new_format,
    "source": str(log),
    "unmatched_room_tick_lines": unmatched,
    "per_room_actor_tick_gap_count": gaps if new_format else None,
    "durably_published_tick_events": dict(counts) if counts is not None else None,
    "rooms_with_tick_events": {k:len(v) for k,v in rooms.items()} if rooms is not None else None,
    "load_tick_events_per_second": [(per_second[i]) for i in range(60)] if per_second is not None else None,
}
result = {
    "source_commit": evidence["source_commit"],
    "evidence_sha256": hashlib.sha256(evidence_bytes).hexdigest(),
    "normal_artifact_sha256": hashlib.sha256(raw).hexdigest(),
    "qualified_p99_upper_ns": controller.normal_gate(normal, tuple(map(tuple, public["normal"])), tuple(public["hot"])),
    "original_seen": normal.status.seen,
    "original_expected": normal.status.expected,
    "before_hot_scheduled_debt_lower_bound": {
        "scope": "Original T0 nominal ticks strictly before the window minus the later maximum observed ACK ordinal. Positive differences prove at least that much debt was already present at T0.",
        "rooms_with_positive_bound": sum(v > 0 for v in lower),
        "total": sum(lower),
        "min": min(lower),
        "median": median(lower),
        "max": max(lower),
        "period_ns": 50_000_000,
    },
    "monotonic_published_actor_ticks": timeline,
}
dest = run / "monotonic-durable-tick-audit.json"
dest.write_text(json.dumps(result, indent=2) + chr(10))
print(dest)
print(json.dumps({k:v for k,v in result.items() if k != "monotonic_published_actor_ticks"}))
print(json.dumps({k:v for k,v in timeline.items() if k != "load_tick_events_per_second"}))

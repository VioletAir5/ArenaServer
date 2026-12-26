from pathlib import Path
import hashlib
import json
import re
import struct
import sys
import zlib

support = Path(__file__).resolve().parent
active = json.loads((support / "public-candidate.json").read_bytes())
run, fixture = Path(active["run"]), Path(active["root"])
closed = json.loads((run / "evidence.json").read_bytes())
assert closed["controller_reaped"] and closed["public_result"]["phases"][-1] == "tail-complete"
comparison_path = support / "day35-dispatch-publication-comparison.json"
comparison = json.loads(comparison_path.read_bytes())
assert comparison["source_commit"] == closed["source_commit"]
candidate = comparison["candidate"]
assert candidate["public_writes"] == candidate["public_replies"] == 6_000_000 and candidate["owned_fixture_reaped"]
profile = json.loads((run / "native-cpu-profile.json").read_bytes())
lobby, = (fixture / "logs").glob("lobby-*.log")
pattern = re.compile(rb"event=hot_offer_timing outcome=(\w+) stage=(\w+) samples=(\d+) total_ns=(\d+) max_ns=(\d+) within_1ms=(\d+) within_5ms=(\d+)")
timings = {}
with lobby.open("rb") as log:
    for line in log:
        match = pattern.search(line)
        if not match:
            continue
        bucket = timings.setdefault(match[1].decode(), {})
        stage = match[2].decode()
        assert stage not in bucket
        count, total, maximum, under1, under5 = map(int, match.groups()[2:])
        assert 0 <= under1 <= under5 <= count and (maximum <= total or not count)
        bucket[stage] = {"count":count, "total_ns":total, "mean_ns":total / count if count else None,
                         "max_ns":maximum, "within_1ms":under1, "within_5ms":under5}
names = {"owner_queue", "prepare", "authority_call", "decision_handoff"}
assert set(timings) == {"rejected", "accepted"}
for name, series in timings.items():
    assert set(series) == names
    counts = {stage["count"] for stage in series.values()}
    assert len(counts) == 1
    count, = counts
    assert count <= 23_347
assert timings["rejected"]["owner_queue"]["count"] > 1_000
hot, = (fixture / "reports").glob("hot-offer-*.bin")
raw = hot.read_bytes()
assert len(raw) == 802128 and raw[:8] == b"HOTOART1"
assert struct.unpack_from("!I", raw, 802112)[0] == zlib.crc32(memoryview(raw)[:802096])
window = closed["public_result"]["normal_warm_status"]
assert window["end_ns"] - window["start_ns"] == 60_000_000_000

def pin(path):
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

dst = support / "day35-dispatch-publication-intake-stage-timing.json"
result = {
    "source_commit": closed["source_commit"],
    "comparison": pin(comparison_path),
    "hot_artifact": pin(hot),
    "source_log": pin(lobby),
    "window_ns": [window["start_ns"], window["end_ns"]],
    "scope": "Sampled sequence modulo 257 equals 1. All four timings of each reported request are contained inside the original unchanged hot window. Queue starts at LobbyService admission after RPC framing and request parsing. Decision handoff ends at service completion or admission notice callback, before transport acknowledgement returns to Gateway.",
    "timings": timings,
    "full_run_gateway_mean_decided_offer_residence_ns": candidate["mean_decided_offer_residence_ns"],
    "native_profile_status": profile.get("status"),
    "transport_timing_scope": "Full-run Gateway aggregate is a different cohort. No same-request subtraction or claim of complete attribution.",
}
dst.write_text(json.dumps(result,indent=2)+chr(10))
print(pin(dst))
for outcome, series in timings.items():
    print(outcome,{key:(row["count"],round(row["mean_ns"]/1000,3) if row["mean_ns"] else None, row["max_ns"], row["count"]-row["within_1ms"]) for key,row in series.items()})
print("gateway mean full-run offer residence ns",result["full_run_gateway_mean_decided_offer_residence_ns"])

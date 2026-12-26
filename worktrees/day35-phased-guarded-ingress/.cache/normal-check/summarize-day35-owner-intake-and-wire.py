from pathlib import Path
import hashlib
import json
import os

support = Path(__file__).resolve().parent
ledger_path = support.parents[4] / ".cache/64day-progress.json"

def read(path):
    return json.loads(Path(path).read_bytes())

def pin(path):
    path = Path(path)
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

def load_pin(ref):
    assert pin(ref["path"]) == ref
    return read(ref["path"])

def describe(name):
    path = support / ("day35-" + name + "-comparison.json")
    comparison = read(path)
    c = comparison["candidate"]
    e = load_pin(c["evidence"])
    m = load_pin(c["measurement"])
    a = load_pin(c["runtime_audit"])
    spec = read(e["spec"])
    env = spec["fixture"]["capacity_environment"]
    assert c["phase"] == "tail-complete"
    assert c["public_writes"] == c["public_replies"] == 6_000_000
    assert c["owned_fixture_reaped"]
    root = Path(e["root"])
    rounds = {}
    budget = int(env["ARENA_ROOM_MESSAGE_BUDGET"])
    for role in ("room-a", "room-b"):
        runlog, = (root / "logs").glob(role + "-*.log")
        stats = [
            r for line in runlog.read_text().splitlines() if line.startswith("{")
            for r in (json.loads(line),)
            if r.get("service") == "room" and r.get("state") == "stopped"
        ]
        stopped, = stats
        assert stopped["active"] == stopped["pending_bytes"] == stopped["pending_operations"] == 0
        assert stopped["computing"] == stopped["rpc_active"] == stopped["journal_pending"] == 0
        assert stopped["journal_closed"] and not stopped["completion_failed"]
        seen = stopped["max_round_operations"]
        rounds[role] = {"source_log": pin(runlog), "budget": budget, "observed_maximum": seen, "observed_excess": max(0, seen - budget)}
    captures = {"charged_cap_bytes": int(env["ARENA_LOBBY_COORDINATOR_DATA_BYTES"]), "peak_charged_bytes": a["formation_timing"]["data_bytes_peak"]}
    assert captures["peak_charged_bytes"] <= captures["charged_cap_bytes"]
    return {
        "label": name, "commit": comparison["source_commit"], "evidence": pin(path),
        "formal_acceptance": comparison["formal_acceptance"],
        "configuration": env,
        "samples": {
            "public_writes": c["public_writes"], "public_replies": c["public_replies"],
            "explicit_public_overload": c["public_input_reply_code_counts"]["1005"],
            "hot_authority_offers_per_second": c["hot_authority_offers_per_second"],
            "ordinary_original_final_wal_ack": c["ordinary_eligible_ack"],
            "ordinary_expected": c["ordinary_expected_ack"],
            "ordinary_observed_over_10ms": m["normal_artifact"]["histogram_over_10ms"],
            "ordinary_qualified_p99_ns": c["ordinary_qualified_p99_ns"],
            "ordinary_including_pre_window_debt_acked": c["published_actor_tick_events"]["load"],
            "peak_service_rss_bytes": c["sampled_service_peak_rss_bytes"],
            "gateway_connections": c["gateway_connections"],
        },
        "data_captures": captures, "actual_worker_rounds": rounds,
        "whole_observer_heap_gate_qualified": c["observer_whole_heap_gate_qualified"],
    }

names = ("readiness-query", "admission-timing", "room-wire-field-scratch", "durable-authority-yield")
records = [describe(name) for name in names]
assert all(r["configuration"] == records[0]["configuration"] for r in records)
assert all(not r["formal_acceptance"] for r in records)
for row in records:
    del row["configuration"]
    print(row["label"],row["samples"],row["data_captures"],{role:r["observed_maximum"] for role,r in row["actual_worker_rounds"].items()})
def measurements(name, path):
    raw=read(path)
    assert raw["source_commit"] == next(r["commit"] for r in records if r["label"]==name)
    return {"artifact":pin(path),"rejected":raw["timings"]["rejected"],
            "accepted":raw["timings"]["accepted"],
            "gateway_whole_run_mean_offer_residence_ns":raw["full_run_gateway_mean_decided_offer_residence_ns"]}
measure = {name:measurements(name,support/path) for name,path in (
    ("admission-timing","day35-hot-intake-stage-timing.json"),
    ("room-wire-field-scratch","day35-room-wire-hot-intake-stage-timing.json"),
    ("durable-authority-yield","day35-durable-authority-yield-intake-timing.json"),
)}
report={
    "scope":"Matched original local I256/W256 benchmark with authority offers and final WAL acknowledgements retained. Each candidate has one run. Phase means describe sampled Authority decisions, not the whole transport.",
    "full_acceptance":False,
    "runs":records,
    "hot_lobby_phase_measurements":measure,
    "known_wire_allocation_comparison":pin(support/"room-wire-allocation-comparison/result.json"),
}
dst=support/"day35-owner-intake-and-wire-results.json"
dst.write_text(json.dumps(report,indent=2)+chr(10))
print(pin(dst))
for name in measure:
 print(name,"rejected owner queue ns",measure[name]["rejected"]["owner_queue"])

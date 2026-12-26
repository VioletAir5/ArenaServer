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

names = ("i256-room-capacity", "data-credit-preflight", "data-credit-floor", "post-revert-i256", "readiness-query")
records = [describe(name) for name in names]
assert all(row["configuration"] == records[0]["configuration"] for row in records)
baseline = [records[0], records[3]]
for record in records:
    del record["configuration"]
out = {
    "scope": "Sequential local I256/W256 full-load observations at a fixed capacity and WAL-ACK definition. One measurement per candidate with one repeated byte-identical baseline.",
    "hard_gates_preserved": "All public frames traverse the original W256 transport, 1000 normal and one hot room play, 6M public writes are scheduled during the 60 second load, original due-to-durable-ACK retains its clock and ordinal definition.",
    "dispositions": {"data-credit-preflight": "reverted", "data-credit-floor": "reverted"},
    "runs": records,
    "baseline_run_spread": {
        "hot_offers_per_second": max(r["samples"]["hot_authority_offers_per_second"] for r in baseline) - min(r["samples"]["hot_authority_offers_per_second"] for r in baseline),
        "original_final_ack_coverage_count": max(r["samples"]["ordinary_original_final_wal_ack"] for r in baseline) - min(r["samples"]["ordinary_original_final_wal_ack"] for r in baseline),
    }
}
result = support / "day35-room-capacity-rechecks.json"
result.write_text(json.dumps(out, indent=2) + chr(10))
print(pin(result))
for r in records:
    print(r["label"], r["formal_acceptance"], r["samples"], r["data_captures"], {k: v["observed_maximum"] for k,v in r["actual_worker_rounds"].items()})

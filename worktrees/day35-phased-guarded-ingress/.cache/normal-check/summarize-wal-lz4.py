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

import collections
import re
import statistics
import struct
import zlib

pattern = re.compile(rb"event=room_tick room_id=(\d+) incarnation=(\d+) tick=(\d+) checksum=(\d+) durable_ack_mono_ns=(\d+)")
names = ("checkpoint-ownership", "wal-lz4")
records = [describe(n) for n in names]
for row in records:
    name = row["label"]
    env = row.pop("configuration")
    row["idle_cache_per_client"] = int(env["ARENA_ROOM_RPC_IDLE_CONNECTIONS"])
    case=read(row["evidence"]["path"])["candidate"]
    original=load_pin(case["evidence"])
    authority=load_pin(case["runtime_audit"])["formation_timing"]
    parts=[authority["heartbeat_lease_batches"],authority["heartbeat_fallback_batches"]]
    batch_total=sum(parts)
    actual=authority.get("heartbeat_jobs",batch_total)
    assert batch_total<=actual<=4*batch_total
    layout=load_pin(case["runtime_audit"])["wal_headers_only_no_business_values"]
    row["durable_append_distribution"]=load_pin(case["runtime_audit"])["bound_histogram_summary"]["samples"]["journal.append_sync"]
    if name=="wal-lz4":
        assert layout["KVLC_frames"]>0
        plain_bytes=layout["KVLC_original_payload_bytes"]+24*layout["KVLC_frames"]
        physical=layout["KVLC_bytes"]
        assert 0<physical<plain_bytes
        assert layout["KVLC_original_KVMS_frames"]>0
        row["compressed_wal_frames"]={"frames":layout["KVLC_frames"],"plain_equivalent_bytes":plain_bytes,
                                      "actual_bytes":physical,"bytes_saved":plain_bytes-physical}
    else:
        assert "KVLC_frames" not in layout
    row["heartbeat_wal"]={"fast_batches":parts[0],"fallback_batches":parts[1],"total_batches":batch_total,
                          "jobs":actual,"jobs_minus_batches":actual-batch_total,
                          "job_counter_present":"heartbeat_jobs" in authority}
    root=Path(original["root"])
    normal,=(root/"reports").glob("normal-ack-*.bin")
    raw=normal.read_bytes()
    assert len(raw)==215536 and raw[:8]==b"NACKRPT1"
    assert struct.unpack_from("!I",raw,215520)[0]==zlib.crc32(memoryview(raw)[:215504])
    normal_rooms={struct.unpack_from("!QQ",raw,512+i*64) for i in range(1000)}
    assert len(normal_rooms)==1000
    clock=original["public_result"]["normal_warm_status"]
    t0,t1=clock["start_ns"],clock["end_ns"]
    assert t1-t0==60_000_000_000
    log,=(root/"logs").glob("lobby-*.log")
    groups=collections.Counter()
    prefixed = 0
    continued = 0
    block = 0
    max_block = 0
    with log.open("rb") as f:
        for line in f:
            m=pattern.search(line)
            if not m:
                block = 0
                continue
            if m.start() != 0:
                block = 0
            block += 1
            max_block = max(max_block, block)
            room,inc,tick,checksum,stamp=map(int,m.groups())
            if t0<=stamp<t1 and (room,inc) in normal_rooms:
                groups[stamp]+=1
                if m.start():
                    prefixed += 1
                else:
                    continued += 1
    published=groups.total()
    assert published==case["published_actor_tick_events"]["load"]==prefixed+continued
    assert 1<=max_block<=16
    assert continued==0
    row["ordinary_log_records"] = {"first_lines":prefixed,"continuation_lines":continued,"largest_block_lines":max_block}
    row["ordinary_durable_tick_groups_including_debt"]={
        "count":len(groups),"published":published,
        "median_ticks_per_group":statistics.median(groups.values()),
        "mean_ticks_per_group":published/len(groups),
        "largest":max(groups.values()),
        "required_mean_at_measured_group_cadence":1_200_000/len(groups),
    }
    print(name,row["samples"],row["heartbeat_wal"],row["ordinary_durable_tick_groups_including_debt"],row["data_captures"])
assert [r["idle_cache_per_client"] for r in records]==[1,1]
result={"scope":"Matched real 1000-room and hot ingress workload with unchanged W256, I256 and byte caps, opt-in LZ4 at the original 512-command limit. Exact scheduled-to-final-WAL ACK is retained. Tick groups include earlier debt.",
        "records":records}
dest=support/"day35-wal-lz4-audited-results.json"
dest.write_text(json.dumps(result,indent=2)+chr(10))
print(pin(dest))

from pathlib import Path
import hashlib
import json
import sys


def read(path):
    return json.loads(Path(path).read_bytes())


def pin(path):
    path = Path(path)
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def summarize(report_path):
    report = read(report_path)
    candidate = report["candidate"]
    proof = candidate["evidence"]
    assert pin(proof["path"]) == proof
    evidence = read(proof["path"])
    assert evidence["controller_reaped"] and evidence["controller_birth_remaining"] is None
    trace = evidence["external_lobby_thread_samples"]
    assert pin(trace["path"])["sha256"] == trace["sha256"]
    samples = read(trace["path"])
    assert isinstance(samples["errors"], int) and samples["errors"] >= 0
    window = evidence["public_result"]["normal_warm_status"]
    start, stop = window["start_ns"], window["end_ns"]
    assert stop - start == 60_000_000_000
    rows = [
        item for item in samples["samples"]
        if start <= item["monotonic_before_ns"] <= item["monotonic_after_ns"] <= stop
    ]
    assert len(rows) >= 55
    max_gap = max(y["monotonic_before_ns"] - x["monotonic_before_ns"] for x, y in zip(rows, rows[1:]))
    assert max_gap <= samples["period_ns"] * 3 // 2
    first, last = rows[0], rows[-1]
    assert first["monotonic_after_ns"] - start < 2_000_000_000
    assert stop - last["monotonic_before_ns"] < 2_000_000_000
    assert first["pid"] == last["pid"] and first["birth"] == last["birth"]
    assert first["threads"].keys() == last["threads"].keys()
    threads = {}
    for tid, old in first["threads"].items():
        new = last["threads"][tid]
        assert old["birth"] == new["birth"]
        fields = ("cpu_ns", "runnable_wait_ns", "write_bytes", "write_calls")
        delta = {f: new[f] - old[f] for f in fields}
        assert all(x >= 0 for x in delta.values())
        threads[tid] = delta
    most_storage = max(threads, key=lambda key: threads[key]["write_bytes"])
    main = str(first["pid"])
    assert most_storage != main
    assert threads[most_storage]["write_bytes"] > 0
    return {"source_commit": report["source_commit"], "comparison": pin(report_path),
            "sample_count": len(rows), "largest_interior_sample_gap_ns": max_gap,
            "whole_fixture_sampling_errors": samples["errors"],
            "span_nanos": last["monotonic_before_ns"] - first["monotonic_before_ns"],
            "owner": threads[main], "all_thread_deltas": threads, "thread_with_most_written_bytes": threads[most_storage],
            "remaining_thread_cpu_ns": sum(v["cpu_ns"] for k, v in threads.items() if k not in {main, most_storage}),
            "hot_authority_offers_per_second": candidate["hot_authority_offers_per_second"],
            "ordinary_eligible_ack": candidate["ordinary_eligible_ack"]}


reports = [summarize(arg) for arg in sys.argv[1:]]
output = Path(__file__).resolve().parent / "day35-coordinator-executor-confirmation-thread-cost.json"
output.write_text(json.dumps({
    "scope": "Read-only /proc samples bracket the interior of the original 60-second HOT window. Writer attribution is by most bytes written, not a probed thread name.",
    "cases": reports,
}, indent=2) + chr(10))
print(pin(output))
for r in reports:
    print(r["source_commit"][:7], r["span_nanos"], r["owner"], r["thread_with_most_written_bytes"])

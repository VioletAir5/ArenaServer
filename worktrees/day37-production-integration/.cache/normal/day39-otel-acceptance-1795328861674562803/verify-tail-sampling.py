#!/usr/bin/env python3
"""Compare default Collector probabilistic and error-first decisions over the same IDs."""
import argparse
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import time


NORMAL, ERRORS, BATCH = 4000, 128, 128
DECISION_WAIT = "2s"


def sha(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
        return digest.hexdigest()


def choose_port():
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        return reserve.getsockname()[1]


def roles(records):
    for resource in records.get("resourceSpans", []):
        for scope in resource.get("scopeSpans", []):
            yield from scope.get("spans", [])


def traces_from(path):
    if not path.exists():
        return {}
    witnesses = {}
    for line in path.read_text().splitlines():
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        for span in roles(request):
            witnesses.setdefault(span["traceId"], []).append(span)
    return witnesses


def fixtures(mark_errors):
    ts = int(time.time_ns())
    ids = set()
    corpus, errors, ordinary = [], set(), set()
    for index in range(NORMAL + ERRORS):
        trace_id = hashlib.sha256(f"arena-sampling-normal-v1/{index}".encode()).hexdigest()[:32]
        assert trace_id not in ids and int(trace_id, 16)
        ids.add(trace_id)
        is_error_cohort = index >= NORMAL
        cohort = errors if is_error_cohort else ordinary
        cohort.add(trace_id)
        root = {
            "traceId": trace_id, "spanId": "abcd000000000001", "flags": 1,
            "name": "sampling.root", "kind": 2,
            "startTimeUnixNano": str(ts), "endTimeUnixNano": str(ts + 100_000),
            "status": {"code": 1},
        }
        corpus.append(root)
        if is_error_cohort:
            corpus.append({**root, "name": "sampling.child", "spanId": "abcd000000000002",
                "parentSpanId":"abcd000000000001", "status": {"code": 2 if mark_errors else 1}})
    return corpus, ordinary, errors


def collector_config(original, port, output_path):
    receiver = "endpoint: 127.0.0.1:4318"
    assert original.count(receiver) == 1
    text = original.replace(receiver, f"endpoint: 127.0.0.1:{port}", 1)
    start, end = text.index("\nexporters:\n"), text.index("\nservice:\n")
    text = text[:start] + "\nexporters:\n  file:\n    path: " + json.dumps(str(output_path)) + "\n" + text[end:]
    assert text.count("exporters: [otlp_http]") == 1
    text = text.replace("exporters: [otlp_http]", "exporters: [file]", 1)
    # Preserve the production processor tree byte-for-byte, including policy, default, and capacities.
    block = lambda content: content.split("\nprocessors:", 1)[1].split("\nexporters:", 1)[0]
    assert block(original) == block(text)
    assert "sampling_percentage: ${env:ARENA_TRACE_SAMPLE_PERCENTAGE:-5}" in block(text)
    return text


def send(port, spans):
    conn = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        for pos in range(0, len(spans), BATCH):
            rows = spans[pos:pos + BATCH]
            payload = {
                "resourceSpans":[{
                    "resource":{"attributes":[{"key":"service.name","value":{"stringValue":"arena-sampling-fixture"}}]},
                    "scopeSpans":[{"scope":{"name":"arena.sampling.acceptance"},"spans": rows}],
                }]
            }
            conn.request("POST", "/v1/traces", json.dumps(payload, separators=(",", ":")),
                         {"Content-Type": "application/json", "Accept": "application/json"})
            reply = conn.getresponse()
            body = reply.read(4097)
            assert reply.status == 200 and len(body) <= 4096, (reply.status, body)
            partial = json.loads(body or b"{}").get("partialSuccess", {})
            assert int(partial.get("rejectedSpans", 0)) == 0, partial
    finally:
        conn.close()


def run(binary, raw, evidence, name, mark_errors):
    path = evidence / f"sampling-{name}.jsonl"
    cfg = evidence / f"sampling-{name}.yaml"
    log = evidence / f"sampling-{name}.collector.log"
    assert not path.exists(), path
    env = os.environ.copy()
    for key in ("ARENA_TRACE_SAMPLE_PERCENTAGE", "ARENA_TRACE_BACKEND"):
        env.pop(key, None)
    env["ARENA_TRACE_DECISION_WAIT"] = DECISION_WAIT
    port = choose_port()
    cfg.write_text(collector_config(raw, port, path))
    checked = subprocess.run([str(binary), "validate", "--config", str(cfg)], env=env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True, timeout=15)
    (evidence / f"sampling-{name}.config.log").write_text(checked.stdout)
    spans, ordinary, errors = fixtures(mark_errors)
    with log.open("wb") as output:
        process = subprocess.Popen([str(binary), "--config", str(cfg)], env=env, stdout=output,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            expires = time.monotonic() + 10
            while True:
                assert process.poll() is None, log
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.2):
                        break
                except OSError:
                    assert time.monotonic() < expires, log
                    time.sleep(.05)
            before = time.monotonic()
            send(port, spans)
            submitted_seconds = time.monotonic() - before
            # Complete the decision window and the production batch timer.
            until = time.monotonic() + 3.3
            while time.monotonic() < until:
                assert process.poll() is None, log
                time.sleep(.05)
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
            assert process.wait(timeout=10) == 0, log

    captured = traces_from(path)
    kept = set(captured)
    assert kept <= ordinary | errors
    assert all(len(captured[trace]) == 1 for trace in kept & ordinary)
    for trace in kept & errors:
        by_name = {span["name"]: span for span in captured[trace]}
        assert len(captured[trace]) == len(by_name) == 2
        assert by_name["sampling.root"]["status"]["code"] == 1
        assert by_name["sampling.child"]["status"]["code"] == (2 if mark_errors else 1)
        assert by_name["sampling.child"]["parentSpanId"] == by_name["sampling.root"]["spanId"]
    evidence_row = {
        "trace_population": len(ordinary | errors),
        "spans_submitted_and_acknowledged": len(spans),
        "submitted_seconds": submitted_seconds,
        "normal_kept": len(kept & ordinary),
        "normal_ratio_percent": len(kept & ordinary) * 100 / len(ordinary),
        "comparison_cohort_kept": len(kept & errors),
        "comparison_cohort_total": len(errors),
        "captured_spans": sum(map(len, captured.values())),
        "collector_exit_code": process.returncode,
        "output": {"path": str(path), "sha256": sha(path)},
        "collector_log": {"path": str(log), "sha256": sha(log)},
        "config": {"path": str(cfg), "sha256": sha(cfg)},
        "sampled_trace_ids_sha256": hashlib.sha256("\n".join(sorted(kept)).encode()).hexdigest(),
    }
    return kept & ordinary, kept & errors, evidence_row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collector", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    version = subprocess.check_output([str(args.collector), "--version"], text=True, timeout=10).strip()
    assert version.endswith("0.165.0"), version
    raw = args.config.read_text()
    with_errors, error_cases, errors_row = run(args.collector, raw, args.evidence, "errors", True)
    baseline, baseline_comparison, base_row = run(args.collector, raw, args.evidence, "all-ok", False)
    assert baseline == with_errors
    assert len(error_cases) == ERRORS
    assert 3.5 <= errors_row["normal_ratio_percent"] <= 6.5
    assert len(baseline_comparison) < ERRORS // 2
    report = {
        "status": "passed",
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "scope": "Synthetic OTLP export sampling through official Collector on loopback, no failure injection",
        "collector": {"path": str(args.collector), "sha256": sha(args.collector), "version": version},
        "production_config": {"path": str(args.config), "sha256": sha(args.config)},
        "runner": {"path": str(Path(__file__)), "sha256": sha(Path(__file__))},
        "temporary_overrides": {"receiver": "private loopback port", "exporter": "official local file exporter",
            "ARENA_TRACE_DECISION_WAIT": DECISION_WAIT,
            "ARENA_TRACE_SAMPLE_PERCENTAGE": "unset, use configured default 5%",
            "processor_tree_byte_identical": True},
        "uniform_trace_ids": {"ordinary": NORMAL, "marked_error_cohort": ERRORS,
            "generation": "SHA-256(arena-sampling-normal-v1/index) first 16 bytes"},
        "normal_ids_unchanged_when_error_priority_triggers": True,
        "error_traces_preserved_with_parent_and_child": len(error_cases),
        "error_traces_kept_only_due_to_priority": len(error_cases - baseline_comparison),
        "marked_errors": errors_row,
        "identical_ids_with_ok_status_on_all_spans": base_row,
    }
    output = args.evidence / "collector-default-sampling.json"
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(output)
    print(json.dumps({"normal_ratio_percent": errors_row["normal_ratio_percent"],
                      "normal_kept": errors_row["normal_kept"], "error_kept": len(error_cases),
                      "error_traces_kept_only_due_to_priority": len(error_cases - baseline_comparison),
                      "sha256": sha(output)}))


if __name__ == "__main__":
    main()

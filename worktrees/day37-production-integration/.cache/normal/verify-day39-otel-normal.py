"""Verify production six-process spans through the official local OTLP collector."""
from argparse import ArgumentParser, Namespace
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time

source = Path(__file__).resolve().parents[2]
build = source / ".cache/release"
pg = source.parents[2] / ".cache/postgresql14/root/usr"
sys.path.insert(0, str(source))
sys.path.insert(0, str(source / "tests/lobby"))
from SupervisedProcessIntegrationTest import PlannedRestartAcceptance, trace_locations


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def revision():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()


def limbo():
    return subprocess.check_output(["git", "status", "--porcelain"], cwd=source, text=True)


def eventually(predicate, deadline):
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(.05)
    return False


def network_ready(port):
    try:
        with socket.create_connection(("127.0.0.1", port), .2):
            return True
    except OSError:
        return False


def stop(process):
    assert process.poll() is None
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=35) == 0


def rows(path, partial=False):
    if not path.exists():
        return []
    assert path.stat().st_size <= 1024 * 1024
    result = []
    for line in path.read_text().splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            if partial:
                continue
            raise
        result.append(row)
    return result


def grouped(records):
    groups = defaultdict(list)
    for batch in records:
        for resource_spans in batch["resourceSpans"]:
            fields = resource_spans["resource"]["attributes"]
            service = next(row["value"]["stringValue"] for row in fields
                           if row["key"] == "service.name")
            assert service in {"gateway", "lobby", "auth", "room", "storage"}
            for scope in resource_spans["scopeSpans"]:
                assert scope["scope"]["name"] == "arena.tracing"
                for span in scope["spans"]:
                    trace_id = span["traceId"]
                    span_id = span["spanId"]
                    parent = span.get("parentSpanId", "")
                    assert re.fullmatch("[0-9a-f]{32}", trace_id)
                    assert re.fullmatch("[0-9a-f]{16}", span_id)
                    assert not parent or re.fullmatch("[0-9a-f]{16}", parent)
                    assert re.fullmatch("[A-Za-z0-9./_-]{1,64}", span["name"])
                    started = int(span["startTimeUnixNano"])
                    ended = int(span["endTimeUnixNano"])
                    assert ended >= started > 0
                    groups[trace_id].append(dict(
                        service=service, name=span["name"], span_id=span_id,
                        parent_span_id=parent, status=span["status"]["code"],
                        started_unix_ns=started, duration_ns=ended-started))
    return groups


def root_span(spans):
    assert len({span["span_id"] for span in spans}) == len(spans)
    by_id = {span["span_id"]: span for span in spans}
    roots = [span for span in spans if not span["parent_span_id"]]
    assert len(roots) == 1
    assert roots[0]["service"] == "gateway"
    for span in spans:
        path = set()
        while span["parent_span_id"]:
            assert span["span_id"] not in path
            path.add(span["span_id"])
            span = by_id[span["parent_span_id"]]
    return roots[0]


def normal_trace_proof(groups):
    roots = {trace: root_span(spans) for trace, spans in groups.items()}
    logins = [trace for trace, root in roots.items() if root["name"] == "gateway.login"]
    matches = [trace for trace, root in roots.items() if root["name"] == "gateway.match.join"]
    settlements = [trace for trace, root in roots.items() if root["name"] == "gateway.settlement"]
    assert len(logins) == 2 and len(matches) == 2 and len(settlements) == 2
    for trace in logins:
        spans = groups[trace]
        assert {s["service"] for s in spans} == {"gateway", "lobby", "auth", "storage"}
        assert {"account.find", "player.get"} <= {s["name"] for s in spans}
    traced_matches = [trace for trace in matches if {
        ("room", "room.create"), ("storage", "match.save_result")
    } <= {(s["service"], s["name"]) for s in groups[trace]}]
    assert len(traced_matches) == 1
    traced_match = traced_matches[0]
    assert {s["service"] for s in groups[traced_match]} >= {"gateway", "lobby", "room", "storage"}
    for trace in settlements:
        assert {s["service"] for s in groups[trace]} >= {"gateway", "lobby"}
    assert all(span["status"] == 1 for spans in groups.values() for span in spans)
    return dict(
        roots_by_operation={name: sorted(trace for trace, root in roots.items() if root["name"] == name)
                            for name in sorted({root["name"] for root in roots.values()})},
        complete_traces={trace: groups[trace] for trace in (*logins, traced_match, *settlements)},
        longest_match_span=max(groups[traced_match], key=lambda span: span["duration_ns"]),
        longest_exported_span=max((span for spans in groups.values() for span in spans),
                                  key=lambda span: span["duration_ns"]),
        match_trace=traced_match,
    )


def error_trace_proof(groups):
    assert len(groups) == 1
    trace, spans = next(iter(groups.items()))
    root = root_span(spans)
    assert root["name"] == "gateway.login" and root["status"] == 2
    assert {"gateway", "lobby", "auth", "storage"} <= {span["service"] for span in spans}
    return dict(error_trace_id=trace, error_spans=spans, retained_errors=1, retained_successes=0)


def run(args, report):
    class Stack(PlannedRestartAcceptance):
        def environment(self):
            return dict(super().environment(), ARENA_TRACE_CONTEXT="1",
                        ARENA_TRACE_SPAN_SOCKET=str(span_socket), ARENA_BATTLE_TICKS="64")
    options = Namespace(
        repository_root=source, report=args.report, descriptor=build / "shared/generated/rpc.desc",
        auth=build / "services/auth/ArenaAuth", lobby=build / "services/lobby/ArenaLobby",
        gateway=build / "services/gateway/app/ArenaServer", room=build / "services/room/worker/ArenaRoom",
        pg_bin=pg / "lib/postgresql/14/bin", pg_share=pg / "share/postgresql/14",
        pg_lib=pg / "lib/x86_64-linux-gnu",
    )
    artifacts = {role: getattr(options, role)
                 for role in ("auth", "lobby", "gateway", "room", "descriptor")}
    bridge_script = source / "tools/runtime/ExportSpans.py"
    artifacts.update(collector=args.collector, bridge=bridge_script, witness=Path(__file__))
    report["artifact_sha256"] = {role: sha(path) for role, path in artifacts.items()}
    report["collector_version"] = subprocess.check_output(
        [str(args.collector), "--version"], text=True, timeout=10).strip()
    with tempfile.TemporaryDirectory(prefix="arena-otel-") as scratch:
        directory = Path(scratch)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        span_socket = directory / "span.sock"
        exported = directory / "spans.jsonl"
        config = directory / "collector.yaml"
        collector_stdout = directory / "collector.log"
        bridge_stdout = directory / "bridge.log"
        config.write_text(json.dumps({
            "receivers": {"otlp": {"protocols": {"http": {"endpoint": f"127.0.0.1:{port}"}}}},
            "processors": {"tail_sampling": {
                "decision_wait": "8s", "num_traces": 512, "expected_new_traces_per_sec": 16,
                "policies": [
                    {"name": "errors", "type": "status_code", "status_code": {"status_codes": ["ERROR"]}},
                    {"name": "normal", "type": "probabilistic",
                     "probabilistic": {"sampling_percentage": 0 if args.error_only else 100}},
                ]}},
            "exporters": {"file": {"path": str(exported)}},
            "service": {"telemetry": {"metrics": {"level": "none"}}, "pipelines": {"traces": {
                "receivers": ["otlp"], "processors": ["tail_sampling"], "exporters": ["file"]}}},
        }))
        with collector_stdout.open("wb") as stdout:
            collector = subprocess.Popen([str(args.collector), "--config=" + str(config)],
                                         stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT)
        bridge = None
        stack = None
        try:
            assert eventually(lambda: collector.poll() is not None or network_ready(port), 12)
            assert collector.poll() is None
            with bridge_stdout.open("wb") as stdout:
                bridge = subprocess.Popen([sys.executable, "-B", str(bridge_script), "--socket",
                                           str(span_socket), "--endpoint", f"http://127.0.0.1:{port}/v1/traces"],
                                          cwd=source, stdin=subprocess.DEVNULL, stdout=stdout,
                                          stderr=subprocess.STDOUT)
            assert eventually(lambda: bridge.poll() is not None or span_socket.exists(), 12)
            assert bridge.poll() is None
            stack = Stack(options)
            try:
                stack.validate_artifacts()
                stack.prepare_database()
                initial_balances = stack.balances()
                stack.start_supervisor()
                starts = stack.lifecycle_starts()
                assert len(starts) == 6
                for entry in starts:
                    env = Path("/proc", str(entry["pid"]), "environ").read_bytes().split(b"\0")
                    assert os.fsencode("ARENA_TRACE_SPAN_SOCKET=" + str(span_socket)) in env
                if args.error_only:
                    denied = stack.connect(True)
                    denied.login(account=b"fixture-missing", error=1003)
                    denied.close()
                report["journey"] = stack.unchanged_journey()
                stack.secrets += (stack.alice_grant["token"].decode(), stack.bob_grant["token"].decode())
                report["settlement"] = stack.actual_settlement()
                assert stack.balances() == {p: initial_balances.get(p, 0) + 10 for p in (42, 43)}
                assert stack.query("SELECT count(*) FROM arena.outbox WHERE settlement_id=%s",
                                   (stack.match,))[0][0] == 1
                for peer in stack.peers:
                    peer.close()
                stack.supervisor.send_signal(signal.SIGTERM)
                assert stack.supervisor.wait(timeout=50) == 0
                assert all(not Path("/proc", str(entry["pid"])).exists() for entry in starts)
                assert not any(row.get("event") in ("forced_kill", "join_timeout", "degraded",
                                                    "failure", "restart_budget_admitted") for row in stack.rows())
                stack.report["passed"] = True
            finally:
                stack.close()
            assert stack.report["passed"] and stack.report["cluster_cleaned"] and stack.report["forced_kills"] == 0
            assert stack.report["parent_fd_baseline"] == stack.report["parent_fd_final"]
            report["production_cleanup"] = dict(
                forced_kills=0, private_postgres_cleaned=True, parent_fd_delta=0,
                service_processes_closed=len(starts))
            stop(bridge)
            bridge_rows = rows(bridge_stdout)
            counts = next(row for row in bridge_rows if row["state"] == "stopped")
            assert counts["received"] == counts["exported"] > 0
            assert not any(counts[name] for name in ("invalid", "queue_full", "export_failed", "drain_timeout"))
            report["bridge"] = counts
            # A new trace can arrive in the bridge drain, so allow the entire decision window.
            def received_sample():
                traces = grouped(rows(exported, partial=True))
                return bool(traces) if args.error_only else sum(map(len, traces.values())) == counts["exported"]
            assert eventually(received_sample, 15)
            # Allow the decision for later traces to fire even in error-only mode.
            if args.error_only:
                time.sleep(9)
            stop(collector)
            raw = exported.read_text()
            stack.assert_no_secrets(raw)
            groups = grouped(rows(exported))
            report["collector_spans"] = sum(map(len, groups.values()))
            report["collector_traces"] = len(groups)
            report["tail_sample_normal_percentage"] = 0 if args.error_only else 100
            report["trace_proof"] = error_trace_proof(groups) if args.error_only else normal_trace_proof(groups)
            if not args.error_only:
                assert report["collector_spans"] == counts["exported"]
            report["otlp_file_sha256"] = sha(exported)
        finally:
            for process in (bridge, collector):
                if process is not None and process.poll() is None:
                    stop(process)
            for path in (collector_stdout, bridge_stdout):
                if path.exists():
                    content = path.read_text()
                    if stack is not None:
                        stack.assert_no_secrets(content)
                    target = args.report.with_suffix("." + path.name)
                    target.write_text(content)
    assert {role: sha(path) for role, path in artifacts.items()} == report["artifact_sha256"]


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--collector", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--error-only", action="store_true")
    args = parser.parse_args()
    args.collector = args.collector.resolve(strict=True)
    args.report = args.report.resolve()
    assert args.report.parent.is_dir() and not args.report.exists()
    report = dict(status="failed", commit=revision(), tracked_clean=False, error_only=args.error_only)
    try:
        assert not limbo()
        report["tracked_clean"] = True
        run(args, report)
        assert not limbo() and revision() == report["commit"]
        report["source_and_artifacts_unchanged_through_run"] = True
        report["status"] = "passed"
    except BaseException as exc:
        report["error_type"] = type(exc).__name__
        report["error_locations"] = trace_locations(exc)
        raise
    finally:
        args.report.write_text(json.dumps(report, indent=2) + "\n")
        print(f"evidence {args.report} {sha(args.report)}", flush=True)


if __name__ == "__main__":
    main()

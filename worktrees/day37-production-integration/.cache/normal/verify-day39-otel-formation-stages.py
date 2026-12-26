"""Compare no-trace and traced latency on balanced private production Supervisor runs."""
import argparse
from collections import Counter
import importlib.util
import json
import math
import os
from pathlib import Path
import signal
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
import time

path = Path(__file__).with_name("verify-day39-otel-normal.py")
spec = importlib.util.spec_from_file_location("normal", path)
normal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(normal)

from JourneyProtocol import Bot, scalar

EXPECTED_COMMIT = "0a3c386"
METHODS = {10: "gateway.login", 44: "gateway.match.status", 58: "gateway.settlement",
           40: "gateway.match.join"}
MEASURED = ("gateway.login", "gateway.match.status", "gateway.settlement")


def percentile(values, p):
    return sorted(values)[math.ceil(len(values) * p) - 1]


def distribution(values):
    return dict(count=len(values), median_ns=statistics.median(values),
                p95_ns=percentile(values, .95), p99_ns=percentile(values, .99),
                max_ns=max(values), samples_ns=values)


def trace_rows(path):
    if not path.exists():
        return []
    assert path.stat().st_size <= 32 * 1024 * 1024
    with path.open() as stream:
        return [json.loads(line) for line in stream]


def begin_config(folder, port):
    config = folder / "collector.yaml"
    config.write_text(json.dumps({
        "receivers": {"otlp": {"protocols": {"http": {"endpoint": f"127.0.0.1:{port}"}}}},
        "exporters": {"file": {"path": str(folder / "spans.jsonl")}},
        "service": {"telemetry": {"metrics": {"level": "none"}}, "pipelines": {"traces": {
            "receivers": ["otlp"], "exporters": ["file"]}}},
    }))
    return config


def run_mode(args, label, enabled, report):
    requests = []
    phase = "setup"

    class TimedBot(Bot):
        def rpc(self, msg, payload, response_msg=None, error=None):
            now = time.monotonic()
            allowed = getattr(self, "_next_packet", now)
            if allowed > now:
                time.sleep(allowed - now)
            self._next_packet = time.monotonic() + .0125
            if msg not in METHODS:
                return super().rpc(msg, payload, response_msg, error)
            begin_unix = time.time_ns()
            begin = time.perf_counter_ns()
            result = super().rpc(msg, payload, response_msg, error)
            finish = time.perf_counter_ns()
            requests.append(dict(operation=METHODS[msg], phase=phase,
                                 started_unix_ns=begin_unix, ended_unix_ns=time.time_ns(),
                                 latency_ns=finish - begin))
            return result

    class Stack(normal.PlannedRestartAcceptance):
        def environment(self):
            result = dict(super().environment(), ARENA_BATTLE_TICKS="64")
            if not hasattr(self, "_timing_port"):
                while True:
                    with socket.socket() as control:
                        control.bind(("127.0.0.1", 0))
                        candidate = control.getsockname()[1]
                    if candidate not in self.ports.values() and candidate != port:
                        self._timing_port = candidate
                        break
                self._timing_nonce = secrets.token_hex(16)
            result.update(
                ARENA_NORMAL_ACK_CAPTURE="1",
                ARENA_NORMAL_ACK_OPERATIONS_PORT=str(self._timing_port),
                ARENA_NORMAL_ACK_REPORT_DIR=str(folder),
                ARENA_NORMAL_ACK_RUN_NONCE=self._timing_nonce,
                ARENA_NORMAL_ACK_SOURCE_PIN=normal.sha(options.lobby),
            )
            if enabled:
                result["ARENA_TRACE_SPAN_SOCKET"] = str(span_socket)
            return result

        def connect(self, websocket=False):
            peer = TimedBot((self.ports["gateway-ws" if websocket else "gateway"], websocket))
            self.peers.append(peer)
            return peer

    row = dict(label=label, tracing=enabled, status="failed")
    report["runs"].append(row)
    options = argparse.Namespace(
        repository_root=normal.source, report=args.report.with_name(f"{args.report.stem}-{label}.json"),
        descriptor=normal.build / "shared/generated/rpc.desc",
        auth=normal.build / "services/auth/ArenaAuth", lobby=normal.build / "services/lobby/ArenaLobby",
        gateway=normal.build / "services/gateway/app/ArenaServer",
        room=normal.build / "services/room/worker/ArenaRoom",
        pg_bin=normal.pg / "lib/postgresql/14/bin", pg_share=normal.pg / "share/postgresql/14",
        pg_lib=normal.pg / "lib/x86_64-linux-gnu",
    )
    with tempfile.TemporaryDirectory(prefix="arena-otel-bench-") as scratch:
        folder = Path(scratch)
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            port = reserved.getsockname()[1]
        span_socket = folder / "spans.sock"
        config = begin_config(folder, port)
        collector = bridge = stack = None
        collector_log = folder / "collector.log"
        bridge_log = folder / "bridge.log"
        try:
            with collector_log.open("wb") as log:
                collector = subprocess.Popen(
                    [str(args.collector), "--config=" + str(config)],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            assert normal.eventually(lambda: collector.poll() is not None or normal.network_ready(port), 12)
            assert collector.poll() is None
            with bridge_log.open("wb") as log:
                bridge = subprocess.Popen(
                    [sys.executable, "-B", str(normal.source / "tools/runtime/ExportSpans.py"),
                     "--socket", str(span_socket), "--endpoint", f"http://127.0.0.1:{port}/v1/traces"],
                    cwd=normal.source, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            assert normal.eventually(lambda: bridge.poll() is not None or span_socket.exists(), 12)
            assert bridge.poll() is None
            stack = Stack(options)
            try:
                stack.validate_artifacts()
                stack.prepare_database()
                stack.start_supervisor()
                initial = stack.sample("bench-ready")
                assert len(initial) == 6
                for pid in initial.values():
                    env = Path("/proc", str(pid), "environ").read_bytes().split(b"\0")
                    assert any(o.startswith(b"ARENA_TRACE_SPAN_SOCKET=") for o in env) == enabled
                    assert b"ARENA_TRACE_CONTEXT=1" not in env

                # Start the login phase before ticket retention begins. Each TCP connection is
                # established outside the timed public operation and always closed afterward.
                for phase, count in (("warmup", args.warmup), ("measured", args.samples)):
                    for _ in range(count):
                        peer = stack.connect()
                        try:
                            grant = stack.grant(peer, account=b"alice")
                            assert grant["player"] == 42
                        finally:
                            peer.close()
                phase = "setup"
                stack.unchanged_journey()
                stack.secrets += (stack.alice_grant["token"].decode(), stack.bob_grant["token"].decode())
                settlement = stack.actual_settlement()
                assert settlement["real_postgres_ack"]
                row["terminal_game_tick"] = settlement["final_tick"]

                for phase, count in (("warmup", args.warmup), ("measured", args.samples)):
                    for index in range(count):
                        def read_ticket():
                            ticket = stack.alice.match_status(stack.alice_ticket)
                            assert scalar(ticket, 2) == stack.alice_ticket
                            assert scalar(ticket, 9) == stack.match

                        def read_settlement():
                            result = stack.alice.result(stack.match)
                            assert result == stack.terminal_result

                        # Balance order within the hot alternating read stream.
                        actions = (read_ticket, read_settlement)
                        for action in (reversed(actions) if index % 2 else actions):
                            action()
                for peer in stack.peers:
                    peer.close()
                stack.supervisor.send_signal(signal.SIGTERM)
                assert stack.supervisor.wait(timeout=50) == 0
                assert all(not Path("/proc", str(pid)).exists() for pid in initial.values())
                assert not any(o.get("event") in ("forced_kill", "join_timeout", "degraded",
                                                  "failure", "restart_budget_admitted")
                               for o in stack.rows())
                stack.report["passed"] = True
            finally:
                stack.close()
            assert stack.report["passed"] and stack.report["cluster_cleaned"]
            assert not stack.report["forced_kills"]
            assert stack.report["parent_fd_baseline"] == stack.report["parent_fd_final"]
            row["production_cleanup"] = dict(roles=6, private_postgres_cleaned=True, parent_fd_delta=0)
            timing = []
            for candidate in sorted(stack.logs.glob("lobby-*.log")):
                for line in candidate.read_text().splitlines():
                    if line.startswith('{"service":"lobby","event":"formation_timing",'):
                        timing.append(json.loads(line))
            assert len(timing) == 1
            row["formation_timing"] = timing[0]
            assert row["formation_timing"]["authority_jobs"]["match_status"]["queued_to_selected"]["count"] > args.samples
            normal.stop(bridge)
            counts = next(o for o in normal.rows(bridge_log) if o.get("state") == "stopped")
            row["bridge_counts"] = counts
            assert counts["received"] == counts["exported"]
            assert not any(counts[name] for name in ("invalid", "queue_full", "export_failed", "drain_timeout"))
            normal.stop(collector)
            output = folder / "spans.jsonl"
            raw = output.read_text() if output.exists() else ""
            stack.assert_no_secrets(raw)
            groups = normal.grouped(trace_rows(output))
            assert bool(groups) == enabled
            assert sum(map(len, groups.values())) == counts["exported"]
            row["scope_counts"] = verify_coverage(requests, groups)
            row["measurements"] = {}
            for operation in MEASURED:
                samples = [q["latency_ns"] for q in requests
                           if q["phase"] == "measured" and q["operation"] == operation]
                assert len(samples) == args.samples
                row["measurements"][operation] = distribution(samples)
            row["collector_spans"] = counts["exported"]
            row["status"] = "measured"
        finally:
            for process in (bridge, collector):
                if process is not None and process.poll() is None:
                    normal.stop(process)
            for log in (bridge_log, collector_log):
                if log.is_file():
                    raw = log.read_text()
                    if stack is not None:
                        stack.assert_no_secrets(raw)
                    options.report.with_suffix("." + log.name).write_text(raw)


def verify_coverage(requests, groups):
    totals = Counter(q["operation"] for q in requests)
    by_phase = Counter((q["phase"], q["operation"]) for q in requests)
    actual = Counter()
    for spans in groups.values():
        root = normal.root_span(spans)
        operation = root["name"]
        assert operation in totals and root["status"] == 1
        assert {"gateway", "lobby"} <= {s["service"] for s in spans}
        if operation == "gateway.login":
            assert {"auth", "storage"} <= {s["service"] for s in spans}
        actual[operation] += 1
    result = {"totals": {}, "measured": {}}
    for operation, total in sorted(totals.items()):
        assert actual[operation] <= total
        measured = by_phase["measured", operation]
        result["totals"][operation] = dict(
            public_requests=total, complete_exported_roots=actual[operation],
            warmup=by_phase["warmup", operation], setup=by_phase["setup", operation],
            measured=measured)
        if measured:
            # Match by independently counted operation, not realtime buckets. With no
            # known root attr for request ID this remains a lower bound when anything
            # is missing. WSL realtime readings can step within a healthy run.
            conservative = max(0, actual[operation] - (total - measured))
            result["measured"][operation] = dict(
                public_requests=measured, complete_exported_roots_at_least=conservative,
                ratio_at_least=conservative / measured)
    starts = [item["started_unix_ns"] for item in requests]
    result["client_realtime_start_regressions"] = sum(
        right < left for left, right in zip(starts, starts[1:]))
    return result

def compare(runs):
    result = {}
    for operation in MEASURED:
        pooled = {}
        for enabled in (False, True):
            pool = [n for row in runs if row["tracing"] is enabled
                    for n in row["measurements"][operation]["samples_ns"]]
            pooled["on" if enabled else "off"] = {k: v for k, v in distribution(pool).items()
                                                    if k != "samples_ns"}
        pairs = []
        for index in range(0, len(runs), 2):
            assert runs[index]["tracing"] != runs[index + 1]["tracing"]
            off, on = sorted(runs[index:index + 2], key=lambda x: x["tracing"])
            p99_off = off["measurements"][operation]["p99_ns"]
            p99_on = on["measurements"][operation]["p99_ns"]
            pairs.append(dict(off_ns=p99_off, on_ns=p99_on,
                              relative_percent=(p99_on / p99_off - 1) * 100))
        percent = (pooled["on"]["p99_ns"] / pooled["off"]["p99_ns"] - 1) * 100
        result[operation] = dict(pooled=pooled, pooled_relative_percent=percent, pairs=pairs)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collector", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=256)
    parser.add_argument("--warmup", type=int, default=24)
    parser.add_argument("--pairs", type=int, default=4)
    args = parser.parse_args()
    args.collector = args.collector.resolve(strict=True)
    args.report = args.report.resolve()
    assert args.report.parent.is_dir() and not args.report.exists()
    assert 100 <= args.samples <= 1200 and 8 <= args.warmup <= 100 and 2 <= args.pairs <= 8
    assert args.pairs % 2 == 0, "balanced pair count must be even"
    artifacts = dict(
        collector=args.collector, supervisor=normal.source / "tools/runtime/RunServices.py",
        bridge=normal.source / "tools/runtime/ExportSpans.py", prior_witness=path, runner=Path(__file__),
        **{name: normal.build / relative for name, relative in {
            "gateway": "services/gateway/app/ArenaServer", "lobby": "services/lobby/ArenaLobby",
            "room": "services/room/worker/ArenaRoom", "auth": "services/auth/ArenaAuth",
            "descriptor": "shared/generated/rpc.desc"}.items()})
    hashes = {name: normal.sha(disk) for name, disk in artifacts.items()}
    evidence = Path((path.parent / "day39-active-otel-evidence").read_text().strip()) / "live-collector.json"
    qualified = json.loads(evidence.read_text())
    assert qualified["status"] == "passed"
    assert qualified["artifact_sha256"]["collector"] == hashes["collector"]
    assert qualified["commit"] == normal.revision()
    evidence_names = ("gateway", "lobby", "room", "auth", "descriptor", "bridge")
    assert all(qualified["artifact_sha256"][name] == hashes[name] for name in evidence_names)
    report = dict(
        status="failed", commit=normal.revision(), runs=[],
        normal_collector_qualification_sha256=normal.sha(evidence),
        artifact_sha256=hashes, samples=args.samples, warmup=args.warmup, pairs=args.pairs,
        pacing_min_interval_ms=12.5,
        pacing_scope="Per connection, outside measured request interval; existing packet rate limits retained.",
        scope="Serial TCP request latency, excluding connection setup, through the normal six-service supervisor. "
              "Paired fresh databases and balanced OFF/ON vs ON/OFF order. "
              "Collector and bridge are present for both modes, with 100% of valid spans exported in ON. "
              "Local WSL, healthy serial client. Authority and WAL observers enabled equally; timing is diagnostic and does not replace the ordinary P99 criterion.")
    total_start = time.monotonic()
    try:
        assert report["commit"].startswith(EXPECTED_COMMIT) and not normal.limbo()
        run_number = 0
        for pair in range(args.pairs):
            for enabled in ((False, True) if pair % 2 == 0 else (True, False)):
                run_number += 1
                label = f"{run_number:02d}-{'on' if enabled else 'off'}"
                print(f"starting {label}", flush=True)
                run_mode(args, label, enabled, report)
                print(f"measured {label}", flush=True)
        report["comparison"] = compare(report["runs"])
        report["nominal_p99_under_five_percent"] = all(
            result["pooled_relative_percent"] < 5 for result in report["comparison"].values())
        report["every_paired_p99_under_five_percent"] = all(
            p["relative_percent"] < 5
            for result in report["comparison"].values() for p in result["pairs"])
        report["on_complete_root_coverage"] = {
            operation: {
                field: sum(o["scope_counts"]["measured"][operation][field]
                           for o in report["runs"] if o["tracing"])
                for field in ("public_requests", "complete_exported_roots_at_least")}
            for operation in MEASURED}
        assert normal.revision() == report["commit"] and not normal.limbo()
        assert {name: normal.sha(disk) for name, disk in artifacts.items()} == hashes
        report["source_and_artifacts_unchanged_through_run"] = True
        report["status"] = "measured"
    except BaseException as exc:
        report["error_type"] = type(exc).__name__
        report["error_locations"] = normal.trace_locations(exc)
        raise SystemExit(1) from None
    finally:
        report["elapsed_seconds"] = time.monotonic() - total_start
        args.report.write_text(json.dumps(report, indent=2) + "\n")
        print(f"evidence {args.report} {normal.sha(args.report)}", flush=True)


if __name__ == "__main__":
    main()

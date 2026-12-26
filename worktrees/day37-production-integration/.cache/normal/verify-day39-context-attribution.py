"""Measure seeded, paced Day39 latency through a private production Supervisor."""
import argparse
from collections import Counter
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path, PurePosixPath
import random
import signal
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

QUALIFIED_COMMIT = "0a3c3862fca61e2ee6f005e443a3087855742bcf"
PACE_MIN_NS = 12_500_000
PACE_JITTER_NS = 7_500_000
SAMPLE_PERCENTAGE = 5
DEPLOYMENT_CONFIG = normal.source / "deploy/otel/arena-traces.yaml"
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
    deployed = DEPLOYMENT_CONFIG.read_text()
    bind = "endpoint: 127.0.0.1:4318"
    assert deployed.count(bind) == 1
    private = deployed.replace(bind, f"endpoint: 127.0.0.1:{port}", 1)
    receivers_and_processors, remainder = private.split("\nexporters:\n", 1)
    _, pipeline = remainder.split("\nservice:\n", 1)
    assert pipeline.count("exporters: [otlp_http]") == 1
    pipeline = pipeline.replace("exporters: [otlp_http]", "exporters: [file]")
    destination = json.dumps(str(folder / "spans.jsonl"))
    config.write_text(receivers_and_processors + f"\nexporters:\n  file:\n    path: {destination}\n"
                      "\nservice:\n  telemetry:\n    metrics:\n      level: none\n" + pipeline)
    return config


def collector_environment(args):
    return dict(os.environ, ARENA_TRACE_DECISION_WAIT=f"{args.decision_wait}s",
                ARENA_TRACE_SAMPLE_PERCENTAGE=str(SAMPLE_PERCENTAGE))


def validate_collector(args, config, log):
    with log.open("wb") as output:
        subprocess.run([str(args.collector), "validate", f"--config={config}"],
                       stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                       timeout=20, env=collector_environment(args), check=True)


def checked_test_delta(head):
    subprocess.run(["git", "merge-base", "--is-ancestor", QUALIFIED_COMMIT, head],
                   cwd=normal.source, check=True)
    paths = subprocess.check_output(
        ["git", "diff", "--no-renames", "--name-only", "-z", QUALIFIED_COMMIT, head],
        cwd=normal.source, text=True)
    paths = [PurePosixPath(path) for path in paths.split("\0") if path]
    for path in paths:
        assert path.parts[0] == "tests", path
        assert (path.suffix in (".cpp", ".h", ".hpp") or path.name == "CMakeLists.txt"
                or str(path) == "tests/domain/RunDeterministicDomain.py"), path
    return [str(path) for path in paths]


def seed_for(pair_seed, connection_id, phase):
    return int.from_bytes(hashlib.sha256(
        f"{pair_seed}/{connection_id}/{phase}".encode()).digest()[:8], "big")


def process_cpu_ticks(pid):
    rest = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()
    return int(rest[11]) + int(rest[12])


def run_mode(args, label, profile, report, pair_seed):
    enabled = profile == "spans"
    requests = []
    planned_measured_gaps = []
    min_actual_gap_ns = None
    phase = "setup"

    class TimedBot(Bot):
        def __init__(self, destination, connection_id):
            super().__init__(destination)
            self.connection_id = connection_id
            self.previous_rpc_ns = None
            self.phase_rng = {}

        def rpc(self, msg, payload, response_msg=None, error=None):
            nonlocal min_actual_gap_ns
            rng = self.phase_rng.get(phase)
            if rng is None:
                rng = self.phase_rng[phase] = random.Random(seed_for(pair_seed, self.connection_id, phase))
            gap = PACE_MIN_NS + rng.randrange(PACE_JITTER_NS + 1)
            previous = self.previous_rpc_ns
            allowed = (time.perf_counter_ns() if previous is None else previous) + gap
            now = time.perf_counter_ns()
            while now < allowed:
                time.sleep((allowed - now) / 1e9)
                now = time.perf_counter_ns()
            if previous is not None:
                actual = now - previous
                min_actual_gap_ns = actual if min_actual_gap_ns is None else min(min_actual_gap_ns, actual)
            self.previous_rpc_ns = now
            if msg not in METHODS:
                return super().rpc(msg, payload, response_msg, error)
            if phase == "measured":
                planned_measured_gaps.append((self.connection_id, METHODS[msg], gap))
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
            if enabled:
                result["ARENA_TRACE_SPAN_SOCKET"] = str(span_socket)
            if profile == "context":
                result["ARENA_TRACE_CONTEXT"] = "1"
            return result

        def connect(self, websocket=False):
            peer = TimedBot((self.ports["gateway-ws" if websocket else "gateway"], websocket),
                            len(self.peers))
            self.peers.append(peer)
            return peer

    row = dict(label=label, tracing=enabled, profile=profile, status="failed", pair_seed=pair_seed)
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
        config_log = folder / "collector-config.log"
        row["collector_config_sha256"] = normal.sha(config)
        try:
            validate_collector(args, config, config_log)
            with collector_log.open("wb") as log:
                collector = subprocess.Popen(
                    ["taskset", "-c", args.exporter_cpus, str(args.collector), "--config=" + str(config)],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    env=collector_environment(args))
            assert normal.eventually(lambda: collector.poll() is not None or normal.network_ready(port), 12)
            assert collector.poll() is None
            with bridge_log.open("wb") as log:
                bridge = subprocess.Popen(
                    ["taskset", "-c", args.exporter_cpus, sys.executable, "-B", str(normal.source / "tools/runtime/ExportSpans.py"),
                     "--socket", str(span_socket), "--endpoint", f"http://127.0.0.1:{port}/v1/traces"],
                    cwd=normal.source, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            assert normal.eventually(lambda: bridge.poll() is not None or span_socket.exists(), 12)
            assert bridge.poll() is None
            exporter_set = set(map(int, args.exporter_cpus.split(",")))
            assert os.sched_getaffinity(collector.pid) == os.sched_getaffinity(bridge.pid) == exporter_set
            assert not (exporter_set & os.sched_getaffinity(0))
            stack = Stack(options)
            try:
                stack.validate_artifacts()
                stack.prepare_database()
                stack.start_supervisor()
                initial = stack.sample("bench-ready")
                assert len(initial) == 6
                for role, pid in initial.items():
                    assert os.sched_getaffinity(pid) == os.sched_getaffinity(0)
                    env = Path("/proc", str(pid), "environ").read_bytes().split(b"\0")
                    assert any(o.startswith(b"ARENA_TRACE_SPAN_SOCKET=") for o in env) == enabled
                    assert (b"ARENA_TRACE_CONTEXT=1" in env) == (profile == "context" and role == "gateway")

                observed_pids = {"collector":collector.pid, "bridge":bridge.pid, **initial}
                cpu_before = {role:process_cpu_ticks(pid) for role,pid in observed_pids.items()}
                probes_started = time.monotonic_ns()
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
                cpu_after = {role:process_cpu_ticks(pid) for role,pid in observed_pids.items()}
                row["business_window"] = dict(elapsed_ns=time.monotonic_ns()-probes_started,
                    cpu_tick_hz=os.sysconf("SC_CLK_TCK"),
                    cpu_ticks={role:cpu_after[role]-count for role,count in cpu_before.items()})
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
            normal.stop(bridge)
            counts = next(o for o in normal.rows(bridge_log) if o.get("state") == "stopped")
            row["bridge_counts"] = counts
            assert counts["received"] == counts["exported"]
            assert bool(counts["received"]) == enabled
            assert not any(counts[name] for name in ("invalid", "queue_full", "export_failed", "drain_timeout"))
            # Allow the last trace received during the bridge drain its full decision interval
            # and the batch timeout. This happens after all client timing is complete.
            if enabled:
                time.sleep(args.decision_wait + 2)
            normal.stop(collector)
            output = folder / "spans.jsonl"
            raw = output.read_text() if output.exists() else ""
            stack.assert_no_secrets(raw)
            groups = normal.grouped(trace_rows(output))
            sampled_spans = sum(map(len, groups.values()))
            assert 0 <= sampled_spans <= counts["exported"]
            row["sampled_requests"] = verify_samples(requests, groups)
            row["collector_sampled"] = dict(traces=len(groups), spans=sampled_spans)
            row["bridge_received_spans"] = counts["received"]
            row["bridge_accepted_spans"] = counts["exported"]
            row["minimum_observed_connection_gap_ns"] = min_actual_gap_ns
            assert min_actual_gap_ns is not None and min_actual_gap_ns >= PACE_MIN_NS
            row["planned_measured_gaps_sha256"] = hashlib.sha256(
                json.dumps(planned_measured_gaps, separators=(",", ":")).encode()).hexdigest()
            row["measurements"] = {}
            for operation in MEASURED:
                samples = [q["latency_ns"] for q in requests
                           if q["phase"] == "measured" and q["operation"] == operation]
                assert len(samples) == args.samples
                row["measurements"][operation] = distribution(samples)
            row["status"] = "measured"
        finally:
            for process in (bridge, collector):
                if process is not None and process.poll() is None:
                    normal.stop(process)
            for log in (bridge_log, collector_log, config_log):
                if log.is_file():
                    raw = log.read_text()
                    if stack is not None:
                        stack.assert_no_secrets(raw)
                    options.report.with_suffix("." + log.name).write_text(raw)


def verify_samples(requests, groups):
    public = Counter(row["operation"] for row in requests)
    measured = Counter(row["operation"] for row in requests if row["phase"] == "measured")
    observed = Counter()
    for spans in groups.values():
        root = normal.root_span(spans)
        operation = root["name"]
        assert operation in public and root["status"] == 1
        assert {"gateway", "lobby"} <= {span["service"] for span in spans}
        if operation == "gateway.login":
            assert {"auth", "storage"} <= {span["service"] for span in spans}
        observed[operation] += 1
    for operation, count in observed.items():
        assert count <= public[operation]
    starts = [item["started_unix_ns"] for item in requests]
    return dict(
        operations={operation: dict(public_requests=total, measured_requests=measured[operation],
                                   sampled_roots=observed[operation])
                    for operation, total in sorted(public.items())},
        client_realtime_start_regressions=sum(right < left for left, right in zip(starts, starts[1:])),
        scope="Collector output is sampled across setup, warm-up and measured phases. "
              "Bridge counts prove unsampled delivery totals through HTTP; neither count alone proves full roots.")


def compare_profiles(runs):
    result = {}
    for operation in MEASURED:
        runs_by_group = [runs[index:index+3] for index in range(0, len(runs), 3)]
        profiles = ("off", "context", "spans")
        comparisons = (("off", "context"), ("context", "spans"), ("off", "spans"))
        pooled = {}
        for profile in profiles:
            pool = [value for row in runs if row["profile"] == profile
                    for value in row["measurements"][operation]["samples_ns"]]
            pooled[profile] = distribution(pool)
            del pooled[profile]["samples_ns"]
        groups = []
        for group in runs_by_group:
            assert len(set(row["pair_seed"] for row in group)) == 1
            assert len(set(row["planned_measured_gaps_sha256"] for row in group)) == 1
            p99 = {row["profile"]: row["measurements"][operation]["p99_ns"] for row in group}
            groups.append(dict(seed=group[0]["pair_seed"], order=[row["profile"] for row in group],
                               p99_ns=p99, relative_percent={f"{a}_to_{b}": (p99[b]/p99[a]-1)*100
                                                            for a,b in comparisons}))
        result[operation] = dict(pooled=pooled, groups=groups,
            pooled_relative_percent={f"{a}_to_{b}": (pooled[b]["p99_ns"]/pooled[a]["p99_ns"]-1)*100
                                     for a,b in comparisons})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collector", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--validate-config", action="store_true")
    parser.add_argument("--exporter-cpus", required=True)
    parser.add_argument("--samples", type=int, default=192)
    parser.add_argument("--warmup", type=int, default=18)
    parser.add_argument("--groups", type=int, default=2)
    parser.add_argument("--seed", type=int, default=390040)
    parser.add_argument("--decision-wait", type=int, default=12)
    args = parser.parse_args()
    args.collector = args.collector.resolve(strict=True)
    assert 8 <= args.decision_wait <= 30
    if args.validate_config:
        with tempfile.TemporaryDirectory(prefix="arena-otel-config-") as scratch:
            directory = Path(scratch)
            config = begin_config(directory, 43190)
            log = directory / "validate.log"
            validate_collector(args, config, log)
            print(log.read_text(), end="")
            print(f"collector config validated, sampler={SAMPLE_PERCENTAGE}%, decision_wait={args.decision_wait}s")
        return
    assert args.report is not None
    args.report = args.report.resolve()
    assert args.report.parent.is_dir() and not args.report.exists()
    assert 100 <= args.samples <= 1200 and 8 <= args.warmup <= 100
    assert args.groups in (1, 2)
    assert 0 <= args.seed < 2**63 - args.groups
    artifacts = dict(
        collector=args.collector, supervisor=normal.source / "tools/runtime/RunServices.py",
        deployment_config=DEPLOYMENT_CONFIG, bridge=normal.source / "tools/runtime/ExportSpans.py",
        prior_witness=path, runner=Path(__file__),
        **{name: normal.build / relative for name, relative in {
            "gateway": "services/gateway/app/ArenaServer", "lobby": "services/lobby/ArenaLobby",
            "room": "services/room/worker/ArenaRoom", "auth": "services/auth/ArenaAuth",
            "descriptor": "shared/generated/rpc.desc"}.items()})
    hashes = {name: normal.sha(disk) for name, disk in artifacts.items()}
    evidence = Path((path.parent / "day39-active-otel-evidence").read_text().strip()) / "live-collector.json"
    qualified = json.loads(evidence.read_text())
    assert qualified["status"] == "passed" and qualified["commit"] == QUALIFIED_COMMIT
    evidence_names = ("collector", "gateway", "lobby", "room", "auth", "descriptor", "bridge")
    assert all(qualified["artifact_sha256"][name] == hashes[name] for name in evidence_names)
    head = normal.revision()
    report = dict(
        status="failed", commit=head, qualified_binary_commit=QUALIFIED_COMMIT, runs=[],
        normal_collector_qualification_sha256=normal.sha(evidence), artifact_sha256=hashes,
        samples=args.samples, warmup=args.warmup, groups=args.groups, mode="off-context-spans", base_seed=args.seed,
        exporter_cpus=args.exporter_cpus, client_and_services_cpus=sorted(os.sched_getaffinity(0)),
        pacing=dict(minimum_packet_start_interval_ns=PACE_MIN_NS, additional_jitter_ns=PACE_JITTER_NS,
                    seed_scope="pair/connection/phase", measured_interval_excludes_pacing=True),
        collector_policy=dict(ordinary_percentage=SAMPLE_PERCENTAGE, errors_first=True,
                              decision_wait_seconds=args.decision_wait,
                              adjusted="Private receiver, file exporter, bounded diagnostic window and disabled internal metrics."),
        scope="Compare tracing off, production W3C context only, and spans with the standard tail policy. "
              "All arms use identical signed-in traffic shapes and retain the exporter processes on "
              "disjoint CPU affinities. No preload, injected failures or altered service binaries. "
              "Diagnostic scope; does not replace unpinned performance acceptance.")
    total_start = time.monotonic()
    try:
        assert not normal.limbo()
        report["test_only_source_delta"] = checked_test_delta(head)
        run_number = 0
        for index in range(args.groups):
            profiles = ("off", "context", "spans") if index % 2 == 0 else ("spans", "context", "off")
            for profile in profiles:
                run_number += 1
                label = f"{run_number:02d}-{profile}"
                print(f"starting {label}, group_seed={args.seed + index}", flush=True)
                run_mode(args, label, profile, report, args.seed + index)
                print(f"measured {label}", flush=True)
        report["comparison"] = compare_profiles(report["runs"])
        assert normal.revision() == head and not normal.limbo()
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

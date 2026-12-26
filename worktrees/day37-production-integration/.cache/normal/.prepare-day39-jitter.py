from pathlib import Path

base = Path(".cache/normal/verify-day39-otel-overhead.py")
output = base.with_name("verify-day39-otel-overhead-jittered.py")
text = base.read_text()

def replace(before, after):
    global text
    assert text.count(before) == 1, before[:100]
    text = text.replace(before, after)

replace('"""Compare no-trace and traced latency on balanced private production Supervisor runs."""',
        '"""Measure seeded, paced Day39 latency through a private production Supervisor."""')
replace("from collections import Counter\n", "from collections import Counter\nimport hashlib\n")
replace("from pathlib import Path\n", "from pathlib import Path, PurePosixPath\nimport random\n")
replace('EXPECTED_COMMIT = "0a3c386"', '''QUALIFIED_COMMIT = "0a3c3862fca61e2ee6f005e443a3087855742bcf"
PACE_MIN_NS = 12_500_000
PACE_JITTER_NS = 7_500_000
SAMPLE_PERCENTAGE = 5
DEPLOYMENT_CONFIG = normal.source / "deploy/otel/arena-traces.yaml"''')

start = text.index("def begin_config(")
end = text.index("    class Stack(", start)
text = text[:start] + '''def begin_config(folder, port):
    config = folder / "collector.yaml"
    deployed = DEPLOYMENT_CONFIG.read_text()
    bind = "endpoint: 127.0.0.1:4318"
    assert deployed.count(bind) == 1
    private = deployed.replace(bind, f"endpoint: 127.0.0.1:{port}", 1)
    receivers_and_processors, remainder = private.split("\\nexporters:\\n", 1)
    _, pipeline = remainder.split("\\nservice:\\n", 1)
    assert pipeline.count("exporters: [otlp_http]") == 1
    pipeline = pipeline.replace("exporters: [otlp_http]", "exporters: [file]")
    destination = json.dumps(str(folder / "spans.jsonl"))
    config.write_text(receivers_and_processors + f"\\nexporters:\\n  file:\\n    path: {destination}\\n"
                      "\\nservice:\\n  telemetry:\\n    metrics:\\n      level: none\\n" + pipeline)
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
    paths = [PurePosixPath(path) for path in paths.split("\\\\0") if path]
    for path in paths:
        assert path.parts[0] == "tests", path
        assert (path.suffix in (".cpp", ".h", ".hpp") or path.name == "CMakeLists.txt"
                or str(path) == "tests/domain/RunDeterministicDomain.py"), path
    return [str(path) for path in paths]


def seed_for(pair_seed, connection_id, phase):
    return int.from_bytes(hashlib.sha256(
        f"{pair_seed}/{connection_id}/{phase}".encode()).digest()[:8], "big")


def run_mode(args, label, enabled, report, pair_seed):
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

''' + text[end:]

replace('peer = TimedBot((self.ports["gateway-ws" if websocket else "gateway"], websocket))',
        '''peer = TimedBot((self.ports["gateway-ws" if websocket else "gateway"], websocket),
                            len(self.peers))''')
replace('row = dict(label=label, tracing=enabled, status="failed")',
        'row = dict(label=label, tracing=enabled, status="failed", pair_seed=pair_seed)')
replace('''        collector_log = folder / "collector.log"
        bridge_log = folder / "bridge.log"
        try:
            with collector_log.open("wb") as log:''', '''        collector_log = folder / "collector.log"
        bridge_log = folder / "bridge.log"
        config_log = folder / "collector-config.log"
        row["collector_config_sha256"] = normal.sha(config)
        try:
            validate_collector(args, config, config_log)
            with collector_log.open("wb") as log:''')
replace('''                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            assert normal.eventually(lambda: collector.poll()''', '''                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    env=collector_environment(args))
            assert normal.eventually(lambda: collector.poll()''')
replace('''            assert counts["received"] == counts["exported"]
            assert not any(counts[name] for name in ("invalid", "queue_full", "export_failed", "drain_timeout"))
            normal.stop(collector)''', '''            assert counts["received"] == counts["exported"]
            assert bool(counts["received"]) == enabled
            assert not any(counts[name] for name in ("invalid", "queue_full", "export_failed", "drain_timeout"))
            # Allow the last trace received during the bridge drain its full decision interval
            # and the batch timeout. This happens after all client timing is complete.
            if enabled:
                time.sleep(args.decision_wait + 2)
            normal.stop(collector)''')
replace('''            assert bool(groups) == enabled
            assert sum(map(len, groups.values())) == counts["exported"]
            row["scope_counts"] = verify_coverage(requests, groups)''', '''            sampled_spans = sum(map(len, groups.values()))
            assert 0 <= sampled_spans <= counts["exported"]
            row["sampled_requests"] = verify_samples(requests, groups)
            row["collector_sampled"] = dict(traces=len(groups), spans=sampled_spans)
            row["bridge_received_spans"] = counts["received"]
            row["bridge_accepted_spans"] = counts["exported"]
            row["minimum_observed_connection_gap_ns"] = min_actual_gap_ns
            assert min_actual_gap_ns is not None and min_actual_gap_ns >= PACE_MIN_NS
            row["planned_measured_gaps_sha256"] = hashlib.sha256(
                json.dumps(planned_measured_gaps, separators=(",", ":")).encode()).hexdigest()''')
replace('''            row["collector_spans"] = counts["exported"]
            row["status"] = "measured"''', '''            row["status"] = "measured"''')
replace('for log in (bridge_log, collector_log):','for log in (bridge_log, collector_log, config_log):')

start = text.index("def verify_coverage(")
end = text.index("def main():", start)
text = text[:start] + '''def verify_samples(requests, groups):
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

 
def compare(runs, mode):
    result = {}
    for operation in MEASURED:
        pairs = []
        for first, second in zip(runs[::2], runs[1::2]):
            assert first["pair_seed"] == second["pair_seed"]
            assert first["planned_measured_gaps_sha256"] == second["planned_measured_gaps_sha256"]
            if mode == "ab":
                assert first["tracing"] != second["tracing"]
                a, b = sorted((first, second), key=lambda row: row["tracing"])
            else:
                assert first["tracing"] is second["tracing"] is False
                a, b = first, second
            a_ns = a["measurements"][operation]["p99_ns"]
            b_ns = b["measurements"][operation]["p99_ns"]
            pairs.append(dict(first_label=a["label"], second_label=b["label"], pair_seed=a["pair_seed"],
                              first_ns=a_ns, second_ns=b_ns, relative_percent=(b_ns / a_ns - 1) * 100))
        if mode == "aa":
            result[operation] = dict(pairs=pairs, maximum_absolute_pair_variation_percent=max(
                abs(row["relative_percent"]) for row in pairs))
        else:
            pooled = {}
            for enabled in (False, True):
                pool = [ns for row in runs if row["tracing"] is enabled
                        for ns in row["measurements"][operation]["samples_ns"]]
                statistics_without_samples = distribution(pool)
                del statistics_without_samples["samples_ns"]
                pooled["on" if enabled else "off"] = statistics_without_samples
            percent = (pooled["on"]["p99_ns"] / pooled["off"]["p99_ns"] - 1) * 100
            result[operation] = dict(pooled=pooled, pooled_relative_percent=percent, pairs=pairs)
    return result


''' + text[end:]

start = text.index("def main():")
text = text[:start] + '''def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collector", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--validate-config", action="store_true")
    parser.add_argument("--mode", choices=("aa", "ab"), default="ab")
    parser.add_argument("--samples", type=int, default=192)
    parser.add_argument("--warmup", type=int, default=18)
    parser.add_argument("--pairs", type=int, default=2)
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
    assert args.pairs in (1, 2) if args.mode == "aa" else 2 <= args.pairs <= 8 and args.pairs % 2 == 0
    assert 0 <= args.seed < 2**63 - args.pairs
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
        samples=args.samples, warmup=args.warmup, pairs=args.pairs, mode=args.mode, base_seed=args.seed,
        pacing=dict(minimum_packet_start_interval_ns=PACE_MIN_NS, additional_jitter_ns=PACE_JITTER_NS,
                    seed_scope="pair/connection/phase", measured_interval_excludes_pacing=True),
        collector_policy=dict(ordinary_percentage=SAMPLE_PERCENTAGE, errors_first=True,
                              decision_wait_seconds=args.decision_wait,
                              adjusted="Private receiver, file exporter, bounded diagnostic window and disabled internal metrics."),
        scope="Serial public-request latency through private, fresh production Supervisor stacks. "
              "A/A compares OFF/OFF and balanced A/B compares OFF/ON then ON/OFF. "
              "Collector and bridge are present in every arm. "
              "Local WSL, one client, no saturation or failure injection.")
    total_start = time.monotonic()
    try:
        assert not normal.limbo()
        report["test_only_source_delta"] = checked_test_delta(head)
        run_number = 0
        for pair in range(args.pairs):
            modes = (False, False) if args.mode == "aa" else ((False, True) if pair % 2 == 0 else (True, False))
            for enabled in modes:
                run_number += 1
                label = f"{run_number:02d}-{'on' if enabled else 'off'}"
                print(f"starting {label}, pair_seed={args.seed + pair}", flush=True)
                run_mode(args, label, enabled, report, args.seed + pair)
                print(f"measured {label}", flush=True)
        report["comparison"] = compare(report["runs"], args.mode)
        if args.mode == "ab":
            report["nominal_p99_under_five_percent"] = all(
                result["pooled_relative_percent"] < 5 for result in report["comparison"].values())
            report["every_paired_p99_under_five_percent"] = all(
                row["relative_percent"] < 5
                for result in report["comparison"].values() for row in result["pairs"])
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
        args.report.write_text(json.dumps(report, indent=2) + "\\n")
        print(f"evidence {args.report} {normal.sha(args.report)}", flush=True)


if __name__ == "__main__":
    main()
'''
output.write_text(text.replace("\n \ndef compare", "\n\ndef compare"))

"""Prove repeated real MatchJoin coverage using the existing Day 39 Collector witness."""
from argparse import ArgumentParser, Namespace
from collections import defaultdict
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time

base_path = Path(__file__).with_name("verify-day39-otel-normal.py")
spec = importlib.util.spec_from_file_location("day39_normal_witness", base_path)
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
from OnlinePresenceIntegrationTest import scalar

EXPECTED = "0a3c3862fca61e2ee6f005e443a3087855742bcf"
JOIN = "gateway.match.join"
CREATE = ("room", "room.create")
SAVE = ("storage", "match.save_result")


class ExportedSpans:
    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.groups = defaultdict(list)
        self.join_roots = set()
        self.count = 0

    def update(self):
        if not self.path.exists():
            return
        assert self.path.stat().st_size <= 32 * 1024 * 1024
        records = []
        with self.path.open("rb") as stream:
            stream.seek(self.offset)
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                records.append(json.loads(line))
                self.offset += len(line)
        for trace_id, spans in base.grouped(records).items():
            self.groups[trace_id].extend(spans)
            self.count += len(spans)
            for span in spans:
                if not span["parent_span_id"] and span["name"] == JOIN:
                    assert trace_id not in self.join_roots
                    self.join_roots.add(trace_id)


def join_tree(trace_id, groups, expected_async):
    spans = groups[trace_id]
    root = base.root_span(spans)
    assert root["name"] == JOIN
    assert all(span["status"] == 1 for span in spans)
    assert any(span["service"] == "lobby" and span["name"] == "lobby.execute"
               for span in spans)
    by_operation = defaultdict(list)
    for span in spans:
        by_operation[span["service"], span["name"]].append(span)
    assert len(by_operation[CREATE]) == len(by_operation[SAVE]) == expected_async
    return dict(trace_id=trace_id, root_span_id=root["span_id"],
                room_create=by_operation[CREATE], storage_save_result=by_operation[SAVE], spans=spans)


def run(args, report):
    options = Namespace(repository_root=base.source, report=args.report,
                        descriptor=base.build / "shared/generated/rpc.desc",
                        auth=base.build / "services/auth/ArenaAuth",
                        lobby=base.build / "services/lobby/ArenaLobby",
                        gateway=base.build / "services/gateway/app/ArenaServer",
                        room=base.build / "services/room/worker/ArenaRoom",
                        pg_bin=base.pg / "lib/postgresql/14/bin",
                        pg_share=base.pg / "share/postgresql/14",
                        pg_lib=base.pg / "lib/x86_64-linux-gnu")
    bridge_path = base.source / "tools/runtime/ExportSpans.py"
    qualified_path = Path((base_path.parent / "day39-active-otel-evidence").read_text().strip()) / "live-collector.json"
    fixture_paths = {
        "supervised_fixture": base.source / "tests/lobby/SupervisedProcessIntegrationTest.py",
        "journey_fixture": base.source / "tests/lobby/LobbyProcessIntegrationTest.py",
        "client_fixture": base.source / "tests/room/JourneyProtocol.py",
        "supervisor": base.source / "tools/runtime/RunServices.py"}
    artifacts = {name: getattr(options, name)
                 for name in ("auth", "lobby", "gateway", "room", "descriptor")}
    artifacts.update(collector=args.collector, bridge=bridge_path, base_witness=base_path,
                     witness=Path(__file__), qualification=qualified_path, **fixture_paths)
    hashes = {name: base.sha(path) for name, path in artifacts.items()}
    baseline = json.loads(qualified_path.read_text())
    assert baseline["commit"] == EXPECTED and baseline["status"] == "passed"
    assert all(baseline["artifact_sha256"][name] == hashes[name]
               for name in ("auth", "lobby", "gateway", "room", "descriptor", "collector", "bridge"))
    report["artifact_sha256"] = hashes
    report["collector_version"] = subprocess.check_output([str(args.collector), "--version"],
                                                           text=True, timeout=10).strip()
    with tempfile.TemporaryDirectory(prefix="arena-match-coverage-") as temporary:
        directory = Path(temporary)
        span_socket = directory / "span.sock"
        collector_log = directory / "collector.log"
        bridge_log = directory / "bridge.log"
        export_file = directory / "spans.jsonl"
        reader = ExportedSpans(export_file)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        site = f"127.0.0.1:{port}"
        config = directory / "collector.yaml"
        config.write_text(json.dumps({
            "receivers": {"otlp": {"protocols": {"http": {"endpoint": site}}}},
            "exporters": {"file": {"path": str(export_file)}},
            "service": {"telemetry": {"metrics": {"level": "none"}}, "pipelines": {"traces": {
                "receivers": ["otlp"], "exporters": ["file"]}}}
        }))
        report["collector_policy"] = "100% passthrough for coverage measurement"
        report["collector_config_sha256"] = base.sha(config)

        class Stack(base.PlannedRestartAcceptance):
            def environment(self):
                return dict(super().environment(), ARENA_TRACE_CONTEXT="1",
                            ARENA_TRACE_SPAN_SOCKET=str(span_socket), ARENA_BATTLE_TICKS="64")

        collector = bridge = stack = None
        try:
            with collector_log.open("wb") as stdout:
                collector = subprocess.Popen([str(args.collector), f"--config={config}"],
                    stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT)
            assert base.eventually(lambda: collector.poll() is not None or base.network_ready(port), 12)
            assert collector.poll() is None
            with bridge_log.open("wb") as stdout:
                bridge = subprocess.Popen([sys.executable, "-B", str(bridge_path), "--socket",
                    str(span_socket), "--endpoint", f"http://{site}/v1/traces"], cwd=base.source,
                    stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT)
            assert base.eventually(lambda: bridge.poll() is not None or span_socket.exists(), 12)
            assert bridge.poll() is None

            def join(peer, key):
                reader.update()
                before = reader.join_roots.copy()
                report["joins_sent"] += 1
                ticket = scalar(peer.match_join(key), 2)
                assert ticket > 0
                report["joins_publicly_acked"] += 1

                def new_root():
                    reader.update()
                    return bool(reader.join_roots - before)

                assert base.eventually(new_root, 5)
                new = reader.join_roots - before
                assert len(new) == 1
                return ticket, new.pop()

            stack = Stack(options)
            try:
                stack.validate_artifacts()
                stack.prepare_database()
                initial = stack.balances()
                stack.start_supervisor()
                starts = stack.lifecycle_starts()
                assert len(starts) == len({entry["pid"] for entry in starts}) == 6
                for entry in starts:
                    env = Path("/proc", str(entry["pid"]), "environ").read_bytes().split(b"\0")
                    assert os.fsencode(f"ARENA_TRACE_SPAN_SOCKET={span_socket}") in env
                stack.alice, stack.bob = stack.connect(), stack.connect(True)
                stack.alice_grant = stack.grant(stack.alice)
                stack.bob_grant = stack.grant(stack.bob, account=b"bob")
                assert stack.alice_grant["player"] == 42 and stack.bob_grant["player"] == 43
                matches, rooms, tickets = set(), set(), set()
                for index in range(args.games):
                    print(f"healthy game {index + 1}/{args.games}", flush=True)
                    assert stack.alice.query()["room"] == stack.bob.query()["room"] == 0
                    first, second = ((stack.alice, stack.bob) if index % 2 == 0
                                     else (stack.bob, stack.alice))
                    first_ticket, primary_id = join(first, 101 + index * 2)
                    second_ticket, secondary_id = join(second, 102 + index * 2)
                    assert first_ticket != second_ticket and not {first_ticket, second_ticket} & tickets
                    tickets.update((first_ticket, second_ticket))
                    assigned = {}

                    def paired():
                        assigned.update(first.match_status(first_ticket))
                        return scalar(assigned, 4) == 3 and scalar(assigned, 13) != 0

                    stack.until(paired, "both public tickets assigned to a fresh room", 8)
                    stack.match, stack.room = scalar(assigned, 9), scalar(assigned, 13)
                    other = second.match_status(second_ticket)
                    assert scalar(other, 9) == stack.match and scalar(other, 13) == stack.room
                    assert stack.match and stack.match not in matches and stack.room not in rooms
                    matches.add(stack.match)
                    rooms.add(stack.room)
                    state = stack.alice.status()
                    assert state["match"] == stack.match and set(state["snapshot"]["players"]) == {42, 43}
                    stack.alice.ready(state, 42)
                    stack.bob.ready(state, 43)
                    stack.until(lambda: stack.alice.status()["phase"] == 3,
                                "both healthy clients ready and game active", 5)
                    result = stack.actual_settlement()
                    assert stack.query("SELECT count(*) FROM arena.outbox WHERE settlement_id=%s",
                                       (stack.match,))[0][0] == 1
                    report["games"].append(dict(match=stack.match, room=str(stack.room),
                        first_ticket=first_ticket, second_ticket=second_ticket, primary_trace=primary_id,
                        first_transport="tcp" if index % 2 == 0 else "websocket",
                        secondary_trace=secondary_id, settlement=result))
                assert stack.balances() == {p: initial.get(p, 0) + args.games * 10 for p in (42, 43)}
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
            assert stack.report["passed"] and stack.report["cluster_cleaned"]
            assert stack.report["forced_kills"] == 0
            assert stack.report["parent_fd_baseline"] == stack.report["parent_fd_final"]
            report["production_cleanup"] = dict(roles=6, private_postgres_cleaned=True,
                                                 forced_kills=0, parent_fd_delta=0)
            base.stop(bridge)
            bridge_counts = next(row for row in base.rows(bridge_log) if row["state"] == "stopped")
            report["bridge"] = bridge_counts
            assert bridge_counts["received"] == bridge_counts["exported"] > 0
            assert not any(bridge_counts[k] for k in ("invalid", "queue_full", "export_failed", "drain_timeout"))

            def all_exported():
                reader.update()
                return reader.count == bridge_counts["exported"]

            assert base.eventually(all_exported, 12)
            base.stop(collector)
            reader.update()
            assert reader.count == bridge_counts["exported"]
            stack.assert_no_secrets(export_file.read_text())
            root_ids = {game[field] for game in report["games"]
                        for field in ("primary_trace", "secondary_trace")}
            assert len(root_ids) == len(reader.join_roots) == args.games * 2
            assert root_ids == reader.join_roots
            assert report["joins_sent"] == report["joins_publicly_acked"] == len(root_ids)
            for game in report["games"]:
                game["primary_proof"] = join_tree(game["primary_trace"], reader.groups, 1)
                game["secondary_proof"] = join_tree(game["secondary_trace"], reader.groups, 0)
            report["complete_join_roots"] = len(root_ids)
            report["primary_room_storage_paths"] = len(report["games"])
            report["collector_trace_count"] = len(reader.groups)
            report["collector_span_count"] = reader.count
            report["otlp_file_sha256"] = base.sha(export_file)
        finally:
            for process in (bridge, collector):
                if process is not None and process.poll() is None:
                    base.stop(process)
            for log in (collector_log, bridge_log):
                if log.is_file():
                    raw = log.read_text()
                    if stack is not None:
                        stack.assert_no_secrets(raw)
                    args.report.with_suffix(f".{log.name}").write_text(raw)
    assert {name: base.sha(path) for name, path in artifacts.items()} == hashes


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--collector", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--games", type=int, default=10, choices=range(2, 21))
    args = parser.parse_args()
    args.collector = args.collector.resolve(strict=True)
    args.report = args.report.resolve()
    assert args.report.parent.is_dir() and not args.report.exists()
    report = dict(status="failed", commit=base.revision(), games_requested=args.games,
                  joins_sent=0, joins_publicly_acked=0, games=[],
                  scope="Sequential healthy TCP/WS matches with two fixture accounts reused, "
                        "independently numbered public joins and no injected failures.")
    began = time.monotonic()
    try:
        assert report["commit"] == EXPECTED and not base.limbo()
        run(args, report)
        assert base.revision() == EXPECTED and not base.limbo()
        report["source_and_artifacts_unchanged_through_run"] = True
        report["status"] = "passed"
    except BaseException as error:
        report["error_type"] = type(error).__name__
        report["error_locations"] = base.trace_locations(error)
        raise SystemExit(1) from None
    finally:
        report["elapsed_seconds"] = time.monotonic() - began
        args.report.write_text(json.dumps(report, indent=2) + "\n")
        print(f"evidence {args.report} {base.sha(args.report)}", flush=True)


if __name__ == "__main__":
    main()


"""Ordinary offline checks for load-generator bias and capacity evidence."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/load"))
from BusinessBaseline import fingerprint, read, write_json
from BusinessCapacity import QUEUE_ROLES, ROLES, Plateau, boundary, observe_service, parse_gauges, summarize
from BusinessCapacitySlo import HISTOGRAMS, MINIMUM_GOOD, SERVER_RESULTS, capture, summarize as summarize_slos
from BusinessCohortLoad import make_plan
from BusinessLoad import LoadError, SCENARIOS, SECOND, Spec, canonical, percentiles, write_latency_histograms


class BusinessCapacityTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.steps = (Plateau("base", 60000, 10), Plateau("pressure", 50000, 12),
                      Plateau("later", 40000, 15))
        self.spec = Spec(seed=91, input_events=4, rate=3, max_run_seconds=30)
        plan = dict(version=1, rungs=[asdict(step) for step in self.steps], workload=asdict(self.spec),
                    limits=dict(scenario_p99_ns=dict.fromkeys(SCENARIOS, 100),
                                max_failed_cohort_fraction=0.02, max_arrival_error_fraction=0.02,
                                max_client_cpu_cores=0.8, max_observation_gap_ns=20 * SECOND,
                                controlled_error_codes=[1005]))
        write_json(self.root / "capacity-plan.json", dict(plan=plan, sha256=fingerprint(plan)))

    def phase(self, index, *, slow=False, busy=False, queue_over=False, runtime_counters=False):
        try:
            from hdrh.histogram import HdrHistogram
            from hdrh.log import HistogramLogWriter
        except ImportError:
            self.skipTest("optional HDR package not available")
        step = self.steps[index]
        destination = self.root / step.name
        destination.mkdir()
        spec = self.spec
        plan = make_plan(spec, step.cohorts, step.period_ns)
        digest = fingerprint(plan)
        write_json(destination / "plan.json", dict(plan=plan, sha256=digest))
        origin = SECOND + index * 700 * SECOND
        end = origin + step.duration_ns

        def event(phase, due):
            return dict(phase=phase, outcome="ok", intended_due_ns=due,
                        send_started_ns=due, write_completed_ns=due + 1,
                        reply_received_ns=due + 10, terminal_ns=due + 10)

        cohorts, requests = [], []
        milestone = {name: [] for name in SCENARIOS}
        states = Counter()
        for entry in plan["arrivals"]:
            number = entry["cohort"]
            due = origin + entry["offset_ns"]
            if busy and number == step.cohorts - 1:
                states["not_launched_busy"] += 1
                cohorts.append(dict(entry, due_ns=due, seen_ns=due, state="not_launched_busy"))
                continue
            state = "passed"
            states[state] += 1
            events = [event("login", due), event("login", due + 1)]
            events.extend(dict(event("inputs", due + 20 + i), event=i) for i in range(spec.input_events))
            requests.extend(events)
            latencies = {name: [125 if slow and name == "match" else 50] for name in SCENARIOS}
            latencies["login"].append(60)
            for name, values in latencies.items():
                milestone[name].extend(values)
            result = dict(passed=True, milestone_latency_ns=latencies, armed_input_events=spec.input_events,
                          samples=dict(rows=len(events), first_login_frame_write_ns=due + 1))
            cohorts.append(dict(entry, state=state, result=result, due_ns=due, seen_ns=due))
            cohort_dir = destination / str(number)
            cohort_dir.mkdir()
            (cohort_dir / "requests.jsonl").write_text("".join(canonical(row) + "\n" for row in events))
        (destination / "cohorts.jsonl").write_text("".join(canonical(row) + "\n" for row in cohorts))
        hdr = write_latency_histograms(requests, destination / "hdr", step.duration_ns,
                                       HdrHistogram, HistogramLogWriter, scenario_latencies=milestone)
        write_json(destination / "summary.json", dict(
            origin_ns=origin, admission_window_end_ns=end, elapsed_ns=step.duration_ns,
            plan_sha256=digest, planned_cohorts=step.cohorts, terminal_cohorts=step.cohorts,
            states=dict(states), first_login_frames_in_assigned_slots=states["passed"],
            request_outcomes={"ok": len(requests)}, sample_loss=0, physical_samples=len(requests),
            planned_inputs_not_armed=states["not_launched_busy"] * spec.input_events,
            planned_inputs_sampled=states["passed"] * spec.input_events,
            successful_scenario_latency_ns={name: percentiles(values) for name, values in milestone.items()},
            scenarios={name: dict(succeeded=len(values)) for name, values in milestone.items()},
            process_cpu_fraction_of_one_core=0.20, shared_host_cpu_busy_fraction=0.30, hdr=hdr,
        ))
        with (destination / "observations.jsonl").open("w") as stream:
            for tick in range(61):
                for pid, role in enumerate(ROLES, 10):
                    row = dict(role=role, monotonic_ns=origin + tick * 10 * SECOND,
                               pid=pid, start_ticks=123, cpu_time_ns=tick * SECOND, rss_bytes=16384)
                    if role in QUEUE_ROLES:
                        peak = (11 if queue_over else 10) if slow and role == "lobby" else 1
                        row.update(queue_depth=peak, queue_capacity=10)
                    if runtime_counters:
                        row["slo_counters"] = {name: [20 * tick, 20 * tick] for name in MINIMUM_GOOD}
                        if index == 1 and role == "lobby":
                            row["slo_counters"]["arena_tick_durable_ack_lag_seconds"][1] = 17 * tick
                    stream.write(canonical(row) + "\n")
        return destination

    def test_breached_rung_uses_lower_measured_ceiling_and_full_raw_evidence(self):
        self.phase(0)
        self.phase(1, slow=True)
        result = summarize(self.root)
        limit = result["boundary"]
        self.assertEqual(limit["status"], "bracketed")
        self.assertEqual(limit["last_passing"], "base")
        self.assertEqual(limit["first_breach"], "pressure")
        self.assertEqual(limit["candidate_saturation_roles"], ["lobby"])
        self.assertAlmostEqual(limit["safe_ceiling_cohorts_per_second"], 0.70 * 0.02)
        self.assertIn("safe_capacity_rerun", result["pending_verification"])
        self.assertEqual(result["rungs"][1]["slo_breaches"], ["match_p99"])
        self.assertEqual(result["rungs"][1]["services"]["room-a"]["cpu_cores"], 0.1)
        self.assertEqual(result["rungs"][1]["services"]["lobby"]["peak_queue_depth"], 10)

    def test_load_generator_miss_blocks_even_if_service_latency_breaches(self):
        self.phase(0)
        self.phase(1, slow=True, busy=True)
        result = summarize(self.root)
        self.assertEqual(result["boundary"], dict(status="inconclusive_generator",
                                                  first_unverified_rung="pressure"))
        self.assertEqual(result["rungs"][1]["generator_limitations"],
                         ["offered_rate_miss", "client_inflight_limit"])
        self.assertIn("match_p99", result["rungs"][1]["slo_breaches"])

    def test_runtime_alert_is_reported_even_when_scenario_limits_pass(self):
        self.phase(0, runtime_counters=True)
        self.phase(1, runtime_counters=True)
        result = summarize(self.root)
        self.assertEqual(result["boundary"]["status"], "no_breach_observed")
        pressure = result["rungs"][1]
        self.assertEqual(pressure["slo_breaches"], [])
        slos = pressure["services"]["lobby"]["runtime_slos"]
        ack = slos["arena_tick_durable_ack_lag_seconds"]
        self.assertEqual((ack["observed"], ack["compliant"], ack["status"]), (1200, 1020, "alert"))
        self.assertEqual(ack["cutoff_seconds"], 0.01)
        self.assertEqual(slos[SERVER_RESULTS]["status"], "within_alert_budget")

        plan_path = self.root / "capacity-plan.json"
        plan = read(plan_path)["plan"]
        plan["limits"]["required_runtime_slos"] = ["arena_tick_durable_ack_lag_seconds"]
        plan_path.unlink()
        write_json(plan_path, dict(plan=plan, sha256=fingerprint(plan)))
        result = summarize(self.root)
        self.assertEqual(result["boundary"]["first_breach"], "pressure")
        self.assertEqual(result["rungs"][1]["slo_breaches"], ["lobby:arena_tick_durable_ack_lag_seconds"])

        plan["limits"]["required_runtime_slos"] = [SERVER_RESULTS]
        plan_path.unlink()
        write_json(plan_path, dict(plan=plan, sha256=fingerprint(plan)))
        result = summarize(self.root)
        self.assertEqual(result["boundary"]["status"], "no_breach_observed")
        self.assertEqual(result["rungs"][1]["runtime_slo_alerts"],
                         [dict(role="lobby", metric="arena_tick_durable_ack_lag_seconds")])

    def test_required_runtime_slo_cannot_pass_on_an_older_tape(self):
        self.phase(0)
        plan_path = self.root / "capacity-plan.json"
        plan = read(plan_path)["plan"]
        plan["limits"]["required_runtime_slos"] = [SERVER_RESULTS]
        plan_path.unlink()
        write_json(plan_path, dict(plan=plan, sha256=fingerprint(plan)))
        result = summarize(self.root)
        self.assertEqual(result["boundary"]["status"], "inconclusive_runtime_slos")
        self.assertEqual(result["rungs"][0]["missing_required_runtime_slos"], [SERVER_RESULTS])

    def test_slo_prefix_supports_older_tapes_and_rejects_counter_regression(self):
        self.assertIsNone(summarize_slos([{"monotonic_ns": 0}], 0, SECOND))
        first = {"monotonic_ns": 0, "slo_counters": {name: [20, 19] for name in MINIMUM_GOOD}}
        next_rows = {name: [30, 29] for name in MINIMUM_GOOD}
        next_rows[SERVER_RESULTS] = [21, 21]
        second = {"monotonic_ns": SECOND, "slo_counters": next_rows}
        with self.assertRaisesRegex(LoadError, "slo_counter_regression"):
            summarize_slos([first, second], 0, SECOND)

    def test_missing_rungs_cannot_be_replaced_by_later_passing_evidence(self):
        self.phase(0)
        self.phase(2)
        with self.assertRaisesRegex(LoadError, "missing_middle_rung"):
            summarize(self.root)

    def test_queue_bound_and_corrupted_offered_rate_are_rejected(self):
        first = self.phase(0)
        self.phase(1, slow=True, queue_over=True)
        with self.assertRaisesRegex(LoadError, "queue_capacity_exceeded"):
            summarize(self.root)
        summary_path = first / "summary.json"
        data = read(summary_path)
        data["first_login_frames_in_assigned_slots"] -= 1
        summary_path.unlink()
        write_json(summary_path, data)
        with self.assertRaisesRegex(LoadError, "plateau_raw_samples"):
            summarize(self.root)

    def test_metrics_only_accept_the_bound_service_and_unsaturated_gauges(self):
        body = ('# HELP arena_rpc_active Currently retained RPC work.\n'
                'arena_rpc_active{service="room"} 3\n'
                'arena_queue_depth{service="room"} 6\n'
                'arena_metrics_saturated{service="room"} 0\n'
                'arena_rpc_server_results_total{service="room",status="0"} 5\n')
        self.assertEqual(parse_gauges(body, "room"), dict(rpc_active=3, queue_depth=6))
        with self.assertRaisesRegex(LoadError, "metrics_service_or_duplicate"):
            parse_gauges(body, "lobby")
        with self.assertRaisesRegex(LoadError, "metrics_service_or_duplicate"):
            parse_gauges(body + 'arena_queue_depth{service="room"} 1\n', "room")
        with self.assertRaisesRegex(LoadError, "metrics_saturation_or_unavailable"):
            parse_gauges(body.replace('saturated{service="room"} 0', 'saturated{service="room"} 1'), "room")

    def test_loopback_observation_reads_metrics_and_process_identity(self):
        lines = ['arena_queue_depth{service="room"} 5',
                 'arena_queue_capacity{service="room"} 12',
                 'arena_metrics_saturated{service="room"} 0']
        for name, bound in HISTOGRAMS.items():
            lines.append(f'{name}_count{{service="room"}} 50')
            lines.append(f'{name}_bucket{{service="room",le="{bound}"}} 49')
        for status in range(13):
            count = {0: 48, 4: 2}.get(status, 0)
            lines.append(f'{SERVER_RESULTS}{{service="room",status="{status}"}} {count}')
        body = ("\n".join(lines) + "\n").encode("ascii")
        with self.assertRaisesRegex(LoadError, "slo_counter_coverage"):
            capture("\n".join(lines[:-1]), "room")

        class MetricsHandler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path != "/metrics":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with HTTPServer(("127.0.0.1", 0), MetricsHandler) as server, ThreadPoolExecutor(1) as worker:
            server.timeout = 2
            served = worker.submit(server.handle_request)
            pid = os.getpid()
            observation = observe_service("room-b", pid, server.server_port)
            served.result(timeout=3)
        self.assertEqual(observation["role"], "room-b")
        self.assertEqual(observation["pid"], pid)
        self.assertGreater(observation["start_ticks"], 0)
        self.assertGreater(observation["rss_bytes"], 0)
        self.assertEqual(observation["queue_depth"], 5)
        self.assertEqual(observation["queue_capacity"], 12)
        self.assertEqual(observation["slo_counters"]["arena_rpc_server_duration_seconds"], [50, 49])
        self.assertEqual(observation["slo_counters"][SERVER_RESULTS], [50, 48])

    def test_an_increase_in_planned_rate_cannot_substitute_for_measured_rate(self):
        valid = dict(generator_limitations=[], slo_breaches=[], missing_latency_scenarios=[])
        rungs = [dict(valid, name="base", measured_offered_cohorts_per_second=5.0),
                 dict(valid, name="flat", measured_offered_cohorts_per_second=5.0)]
        self.assertEqual(boundary(rungs), dict(status="inconclusive_offered_order",
                                              first_unverified_rung="flat"))

    def test_short_rung_never_qualifies_and_first_breach_needs_a_lower_bracket(self):
        with self.assertRaisesRegex(LoadError, "plateau_under_ten_minutes"):
            Plateau("short", 60000, 9)
        result = boundary([dict(name="first", measured_offered_cohorts_per_second=1.0,
                                generator_limitations=[], slo_breaches=["login_p99"])])
        self.assertEqual(result, dict(status="lower_bracket_missing", first_breach="first"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

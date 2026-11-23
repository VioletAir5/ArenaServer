"""Check continuous scheduling and evidence needed to qualify recovery."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/load"))
import BusinessCapacityRecovery as recovery
from BusinessBaseline import read, write_json
from BusinessCapacity import QUEUE_ROLES, ROLES, Limits, Plateau, reconcile_workload
from BusinessCapacitySlo import SERVER_RESULTS
import BusinessCapacityRecoveryLoad as client
from BusinessCapacityRecoveryLoad import schedule_entries
from BusinessCohortLoad import schedule
from BusinessLoad import SCENARIOS, SECOND, Spec, canonical


class RecoveryTest(unittest.TestCase):
    def test_shared_inflight_limit_survives_cutover(self):
        now = 0
        cutoff = []
        submitted = []

        class Pending:
            def __init__(self, done_ns):
                self.done_ns = done_ns

            def done(self):
                return now >= self.done_ns

            def result(self):
                self.assert_complete()
                return {"state": "passed"}

            def assert_complete(self):
                if not self.done():
                    raise AssertionError("scheduler drained prematurely")

        def sleep(seconds):
            nonlocal now
            now += round(seconds * SECOND)

        def submit(entry, due):
            submitted.append((entry["cohort"], due))
            return Pending(due + (2 * SECOND if entry["cohort"] == 0 else 0))

        arrivals = [dict(cohort=0, offset_ns=0),
                    dict(cohort=1, offset_ns=SECOND, period_ns=2 * SECOND),
                    dict(cohort=2, offset_ns=3 * SECOND, period_ns=2 * SECOND)]
        rows = list(schedule(arrivals, 0, SECOND, 1, submit, lambda: now, sleep,
                             transition=(SECOND, lambda *values: cutoff.append(values))))
        self.assertEqual(cutoff, [(SECOND, SECOND, (0,))])
        self.assertEqual(submitted, [(0, 0), (2, 3 * SECOND)])
        self.assertEqual({row["cohort"]: row["state"] for row in rows},
                         {0: "passed", 1: "not_launched_busy", 2: "passed"})

    def test_continuous_plan_keeps_local_slots_and_safe_rate_ceiling(self):
        pressure = Plateau("pressure", 25000, 24)
        safe = recovery.safe_plateau(pressure, 0.028)
        self.assertLessEqual(safe.planned_rate, 0.028)
        self.assertGreaterEqual(safe.duration_ns, 600 * SECOND)
        plans, entries = schedule_entries(pressure, safe, Spec(seed=5))
        last_pressure, first_safe = entries[pressure.cohorts - 1:pressure.cohorts + 1]
        self.assertEqual(first_safe["offset_ns"], pressure.duration_ns)
        self.assertEqual(first_safe["offset_ns"] - last_pressure["offset_ns"], pressure.period_ns)
        self.assertEqual(first_safe["cohort"], pressure.cohorts)
        self.assertEqual(first_safe["local_cohort"], 0)
        self.assertEqual(first_safe["seed"], plans[1]["arrivals"][0]["seed"])
        self.assertEqual(first_safe["period_ns"], safe.period_ns)

    def test_two_phase_client_produces_reconcilable_artifacts_with_live_overlap(self):
        try:
            from hdrh.histogram import HdrHistogram
            from hdrh.log import HistogramLogWriter
        except ImportError:
            self.skipTest("optional HDR package not available")

        now = 100 * SECOND
        pressure, safe = Plateau("pressure", 25000, 24), Plateau("safe", 40000, 15)
        spec = Spec(input_events=4)
        stage_origin = now + 100_000_000
        pressure_tail = stage_origin + pressure.duration_ns - pressure.period_ns
        transition = stage_origin + pressure.duration_ns
        launched = []

        def sleep(seconds):
            nonlocal now
            now += round(seconds * SECOND)

        class Executor:
            def __init__(self, max_workers, thread_name_prefix):
                self.limit = max_workers

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def submit(self, action, port, accounts, cohort_spec, folder, due):
                launched.append((folder.parent.name, accounts[0]["account"], due, self.limit))
                finish = due + (pressure.period_ns + SECOND if due == pressure_tail else SECOND)

                def result():
                    if now < finish:
                        sleep((finish - now) / SECOND)
                    return action(port, accounts, cohort_spec, folder, due, finish)

                return SimpleNamespace(done=lambda: now >= finish, result=result)

        def record_cohort(port, accounts, cohort_spec, folder, due, finish):
            folder.mkdir()
            events = [dict(phase="login", outcome="ok", intended_due_ns=due, send_started_ns=due,
                           write_completed_ns=due+1, reply_received_ns=due+2, terminal_ns=due+2)]
            for index in range(cohort_spec.input_events):
                events.append(dict(phase="inputs", event=index, outcome="ok", intended_due_ns=due,
                                   send_started_ns=due, reply_received_ns=finish, terminal_ns=finish))
            (folder / "requests.jsonl").write_text("".join(canonical(row) + chr(10) for row in events))
            samples = dict(outcomes={"ok": len(events)}, rows=len(events), first_login_frame_write_ns=due+1)
            result = dict(passed=True, samples=samples, armed_input_events=cohort_spec.input_events,
                          windows=[], scenario_attempts=dict.fromkeys(SCENARIOS, 1),
                          milestone_latency_ns={name: [100] for name in SCENARIOS})
            return dict(state="passed", result=result)

        limits = Limits(dict.fromkeys(SCENARIOS, SECOND), 0.01, 0.02, 0.8, 4*SECOND, [1005])
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            accounts = root / "accounts.json"
            write_json(accounts, {"accounts": [
                {"account": f"bot-{index}", "password": "test-only"}
                for index in range(2*(pressure.cohorts+safe.cohorts))]})
            options = SimpleNamespace(port=12345, inflight=4, accounts_file=accounts, report_dir=root / "load")
            fake_time = SimpleNamespace(monotonic_ns=lambda: now, process_time_ns=lambda: now//100, sleep=sleep)
            with (
                patch.object(client, "time", fake_time),
                patch.object(client, "host_cpu", lambda: (now // 400, now // 100)),
                patch.object(client, "ThreadPoolExecutor", Executor),
                patch.object(client, "run_cohort", record_cohort),
            ):
                client.run(options, (pressure, safe), spec, (HdrHistogram, HistogramLogWriter))
            cutover = read(options.report_dir / "cutover.json")
            self.assertEqual(cutover, dict(due_ns=transition, seen_ns=transition, inflight_limit=4,
                                           pressure_active_cohorts=[pressure.cohorts-1]))
            high = reconcile_workload(options.report_dir / "pressure", pressure, limits, spec)
            low = reconcile_workload(options.report_dir / "safe", safe, limits, spec)
            self.assertEqual(high["end_ns"], low["origin_ns"])
            self.assertEqual(high["failed_cohort_fraction"], 0)
            self.assertEqual(low["failed_cohort_fraction"], 0)
            self.assertEqual(len({entry[1] for entry in launched}), pressure.cohorts + safe.cohorts)
            self.assertEqual(launched[pressure.cohorts], ("safe", f"bot-{2*pressure.cohorts}", transition, 4))

    def test_recovery_needs_real_pressure_carryover_and_prompt_offer(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            workload = root / "load"
            for stage in ("pressure/2", "safe/0"):
                (workload / stage).mkdir(parents=True)
            cutover = 1200 * SECOND
            write_json(workload / "cutover.json", dict(due_ns=cutover, seen_ns=cutover, inflight_limit=4,
                                                      pressure_active_cohorts=[2]))
            tape = []
            services = {role: dict(pid=pid, start_ticks=100, peak_queue_depth=1)
                        for pid, role in enumerate(ROLES, 1)}
            for moment, depth in ((cutover, 3), (cutover + 2*SECOND, 1), (cutover + 5*SECOND, 1)):
                for role in QUEUE_ROLES:
                    tape.append(dict(role=role, monotonic_ns=moment, queue_depth=depth))
            (workload / "observations.jsonl").write_text("".join(canonical(row) + "\n" for row in tape))
            offer = workload / "safe/0/requests.jsonl"
            offer.write_text(canonical(dict(phase="login", write_completed_ns=cutover + 1)) + "\n")
            in_flight = workload / "pressure/2/requests.jsonl"
            in_flight.write_text(canonical(dict(terminal_ns=cutover + 2)) + "\n")
            high = dict(origin_ns=600*SECOND, end_ns=cutover, slo_breaches=[],
                        generator_limitations=[], uncontrolled_request_outcomes=0)
            low = dict(origin_ns=cutover, end_ns=1800*SECOND, slo_breaches=[], missing_latency_scenarios=[],
                       generator_limitations=[], uncontrolled_request_outcomes=0)
            limits = Limits(dict.fromkeys(SCENARIOS, SECOND), 0.01, 0.02, 0.6, 8*SECOND, [1005],
                            required_runtime_slos=[SERVER_RESULTS])
            pressure, safe = Plateau("pressure", 2000, 300), Plateau("safe", 3000, 200)
            policy = recovery.Recovery(deadline_ns=6*SECOND, stable_ns=3*SECOND)
            failed = f"lobby:{SERVER_RESULTS}"
            high_services = {role: dict(row, runtime_slos={
                SERVER_RESULTS: {"status": "alert" if role == "lobby" else "within_alert_budget"}
            }) for role, row in services.items()}
            low_services = {role: dict(row, runtime_slos={
                SERVER_RESULTS: {"status": "within_alert_budget"}
            }) for role, row in services.items()}
            options = (root, policy, limits, Spec(), pressure, safe, dict(services=services),
                       dict(slo_breaches=[failed]), 4, 0.35)
            with patch.object(recovery, "reconcile_workload", side_effect=(high, low, high, low)), \
                    patch.object(recovery, "observations", side_effect=(services, high_services, low_services) * 2):
                report = recovery.analyze(*options)
                self.assertEqual(report["status"], "verified")
                self.assertEqual(report["pressure"]["slo_breaches"], [failed])
                self.assertEqual(report["safe"]["slo_breaches"], [])
                self.assertEqual(report["carried_pressure_cohorts"], [2])
                self.assertEqual(report["queues"]["observed_recovery_ns"], 2*SECOND)
                in_flight.write_text(canonical(dict(terminal_ns=cutover - 1)) + "\n")
                offer.write_text(canonical(dict(phase="login", write_completed_ns=cutover + safe.period_ns)) + "\n")
                report = recovery.analyze(*options)
                self.assertEqual(report["status"], "unverified")
                self.assertIn("safe_first_offer_missed", report["issues"])
                self.assertIn("no_real_pressure_carryover", report["issues"])

    def test_queues_must_share_a_sustained_healthy_window(self):
        with tempfile.TemporaryDirectory() as path:
            tape = Path(path) / "queues.jsonl"
            rows = [("a", 0, 0), ("b", 0, 3), ("a", 2, 3), ("b", 2, 0), ("b", 4, 0), ("a", 4, 0),
                    ("a", 8, 0), ("b", 8, 0)]
            tape.write_text("".join(canonical(dict(role=role, monotonic_ns=at*SECOND, queue_depth=depth)) + "\n"
                                    for role, at, depth in rows))
            stats = recovery.exposure(tape, 0, 10*SECOND, {"a": 1, "b": 1}, recovery.Recovery(3*SECOND, 4*SECOND))
            self.assertEqual(stats["observed_recovery_ns"], 4*SECOND)
            self.assertFalse(stats["recovered_within_deadline"])
            self.assertEqual(stats["roles_exceeding_steady_threshold_after_cutover"], ["a", "b"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

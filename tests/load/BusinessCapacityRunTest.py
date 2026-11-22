"""Verify preparation, disjoint accounts and stopping at the first breach."""
import argparse
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import BusinessCapacityRun as runner
from BusinessBaseline import fingerprint, read, write_json
from BusinessCapacity import ROLES, SCENARIOS, SECOND, validate_plan


def profile():
    return dict(
        version=1, workload=dict(seed=12, input_events=4, rate=3, max_run_seconds=30),
        limits=dict(scenario_p99_ns=dict.fromkeys(SCENARIOS, SECOND), max_failed_cohort_fraction=0.01,
                    max_arrival_error_fraction=0.02, max_client_cpu_cores=0.8,
                    max_observation_gap_ns=5 * SECOND, controlled_error_codes=[1005]),
        rungs=[dict(name=name, period_ms=period, cohorts=600000 // period)
               for name, period in (("base", 60000), ("pressure", 50000), ("later", 40000))],
    )


class CapacityRunTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        cfg = self.root / "plan.json"
        write_json(cfg, profile())
        self.output = self.root / "output"
        self.args = argparse.Namespace(plan=cfg, inflight=16, sample_ms=2000, prepare_only=True,
                                      report_dir=self.output, service_root=self.root, clock_shim=self.root,
                                      pg_bin=self.root, pg_share=self.root, pg_lib=self.root)

    def test_prepare_only_pins_profile_without_creating_processes(self):
        with patch.object(runner, "provenance", return_value={"pinned": True}), \
                patch.object(runner, "MetricsFixture") as fixture:
            self.assertEqual(runner.run(self.args), 0)
            fixture.assert_not_called()
        recorded = read(self.output / "capacity-plan.json")
        self.assertEqual(recorded["sha256"], fingerprint(recorded["plan"]))
        self.assertEqual(recorded["plan"]["rungs"], profile()["rungs"])
        self.assertEqual(recorded["plan"]["sample_period_ms"], 2000)
        self.assertEqual(recorded["plan"]["provenance"], {"pinned": True})

    def test_every_rung_receives_disjoint_credentials(self):
        _, _, plateaus = validate_plan(profile())
        fixture = Mock()

        def seed(folder, warm, count):
            self.assertEqual(warm, 0)
            write_json(folder / "measurement.json",
                       dict(accounts=[{"account": f"user-{index}"} for index in range(2 * count)]))

        fixture.seed_accounts.side_effect = seed
        runner.seed_accounts(fixture, self.root, plateaus)
        allocated = []
        for rung in plateaus:
            rows = read(self.root / f"{rung.name}.accounts.json")["accounts"]
            self.assertEqual(len(rows), 2 * rung.cohorts)
            allocated.extend(row["account"] for row in rows)
        self.assertEqual(len(allocated), len(set(allocated)))

    def test_stops_on_first_breach_and_cleans_one_stack(self):
        self.args.prepare_only = False
        fixture = Mock()
        fixture.cluster.root = self.root
        fixture.report = dict(cluster_cleaned=True, shutdowns=list(ROLES), forced_kills=0)
        pins = dict(host={}, target=dict(binaries={
            binary: {"path": str(self.root / role)} for role, binary in runner.base.BINARIES.items()}))
        verdicts = [
            dict(name="base", generator_limitations=[], slo_breaches=[],
                 missing_latency_scenarios=[], measured_offered_cohorts_per_second=1.0),
            dict(name="pressure", generator_limitations=[], slo_breaches=["login_p99"],
                 missing_latency_scenarios=[], measured_offered_cohorts_per_second=2.0, services={}),
        ]
        with patch.object(runner, "provenance", return_value=pins), \
                patch.object(runner.base, "environment", return_value={}), \
                patch.object(runner, "MetricsFixture", return_value=fixture) as launched, \
                patch.object(runner, "seed_accounts"), patch.object(runner, "run_client") as client, \
                patch.object(runner, "analyze_plateau", side_effect=verdicts), \
                patch.object(runner, "summarize", return_value={"boundary": {"status": "bracketed"}}), \
                redirect_stdout(StringIO()):
            self.assertEqual(runner.run(self.args), 0)
        self.assertEqual([call.args[3].name for call in client.call_args_list], ["base", "pressure"])
        self.assertEqual(launched.call_args.args[0].repository_root, self.root)
        fixture.setup.assert_called_once_with()
        fixture.close.assert_called_once_with()
        self.assertEqual(read(self.output / "fixture.json")["forced_kills"], 0)


    def test_recovery_reuses_the_same_stack_and_reports_only_a_qualified_rate(self):
        configured = profile()
        configured["recovery"] = dict(deadline_ns=10*SECOND, stable_ns=5*SECOND)
        self.args.plan = self.root / "recovery-plan.json"
        write_json(self.args.plan, configured)
        self.args.prepare_only = False
        fixture = Mock()
        fixture.cluster.root = self.root
        fixture.report = dict(cluster_cleaned=True, shutdowns=list(ROLES), forced_kills=0)
        pins = dict(host={}, target=dict(binaries={
            binary: {"path": str(self.root / role)} for role, binary in runner.base.BINARIES.items()}))
        verdicts = [
            dict(name="base", generator_limitations=[], slo_breaches=[],
                 missing_latency_scenarios=[], measured_offered_cohorts_per_second=1/60),
            dict(name="pressure", generator_limitations=[], slo_breaches=["login_p99"],
                 missing_latency_scenarios=[], measured_offered_cohorts_per_second=1/50, services={}),
        ]
        recovered = dict(status="verified", safe={"measured_offered_cohorts_per_second": 0.013})
        summary = dict(boundary=runner.boundary(verdicts), rungs=verdicts)
        with (
            patch.object(runner, "provenance", return_value=pins),
            patch.object(runner.base, "environment", return_value={}),
            patch.object(runner, "MetricsFixture", return_value=fixture),
            patch.object(runner, "seed_accounts", return_value=[]) as seed,
            patch.object(runner, "run_client") as client,
            patch.object(runner, "analyze_plateau", side_effect=verdicts),
            patch.object(runner, "run_recovery") as load,
            patch.object(runner, "analyze_recovery", return_value=recovered),
            patch.object(runner, "summarize", return_value=summary),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(runner.run(self.args), 0)
        self.assertEqual(client.call_count, 2)
        self.assertGreater(seed.call_args.args[-1], 0)
        self.assertIs(load.call_args.args[0], fixture)
        self.assertGreater(load.call_args.args[-1].period_ms, 60_000)
        self.assertLessEqual(load.call_args.args[-1].planned_rate, summary["boundary"]["safe_ceiling_cohorts_per_second"])
        self.assertIs(client.call_args.args[0], fixture)
        fixture.close.assert_called_once_with()
        result = read(self.output / "capacity-report.json")
        self.assertEqual(result["boundary"]["qualified_safe_cohorts_per_second"], 0.013)
        self.assertEqual(result["pending_verification"], ["limiting_resource_attribution"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

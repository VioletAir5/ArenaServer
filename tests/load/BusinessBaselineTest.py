"""Offline tests for baseline reconciliation and variance gates."""
import csv
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/load"))
from BusinessBaseline import SCENARIOS, aggregate, fingerprint, summarize, write_json
from BusinessLoad import LoadError, canonical, percentiles, write_latency_histograms


class BusinessBaselineTest(unittest.TestCase):
    def test_variance_keeps_all_five_and_never_accepts_a_missing_latency(self):
        rows = []
        latencies = {stage: dict(p50=100, p95=1000, p99=10000) for stage in SCENARIOS}
        for rate in (1, 1, 1, 1, 1.3):
            rows.append(dict(completed_cohorts_per_second=rate,
                             scenario_latency_ns={key: value.copy() for key, value in latencies.items()},
                             raw=dict(outcomes={"ok": 1, "transport_timeout": 1},
                                      transport_timeouts=1, business_timeouts=0, not_sent_deadline=0)))
        rows[0]["scenario_latency_ns"]["match"]["p99"] = None
        result = aggregate(rows)
        self.assertEqual(result["all_trials_observed"], 5)
        self.assertEqual(result["transport_timeouts"], 5)
        self.assertEqual(result["statistics"]["completed_cohorts_per_second"]["values"],
                         [1, 1, 1, 1, 1.3])
        self.assertEqual(set(result["failed_variance_gates"]), {"match_p99_ns", "completed_cohorts_per_second"})
        self.assertIsNone(result["statistics"]["match_p99_ns"]["sample_cv_percent"])

    def test_reconcile_terminal_failures_and_timeout_categories_from_csv_and_hdr(self):
        try:
            from hdrh.histogram import HdrHistogram
            from hdrh.log import HistogramLogWriter
        except ImportError:
            self.skipTest("optional HDR package not available")
        with tempfile.TemporaryDirectory() as location:
            root = Path(location)
            spec = dict(seed=12, input_events=8, rate=3, max_run_seconds=30)
            workload = dict(period_ms=60000, warmup=spec, measurement=spec,
                            warmup_cohorts=5, measurement_cohorts=2)
            profile = dict(workload=workload)
            digest = fingerprint(profile)
            write_json(root / "manifest.json", dict(version=1, trial_count=5, profile=profile, profile_sha256=digest))
            events = [
                dict(phase="login", intended_due_ns=100, send_started_ns=100, reply_received_ns=150,
                     terminal_ns=150, outcome="ok"),
                dict(phase="resume", intended_due_ns=100, send_started_ns=100,
                     terminal_ns=300, outcome="transport_timeout"),
                dict(phase="match_join", intended_due_ns=100, send_started_ns=100, reply_received_ns=200,
                     terminal_ns=200, outcome="business_error", code=1004),
                dict(phase="inputs", intended_due_ns=100, terminal_ns=300, outcome="not_sent_deadline"),
            ]
            outcomes = {event["outcome"]: 1 for event in events}
            latencies = {stage: [50] for stage in SCENARIOS}
            by_scenario = {stage: percentiles(values) for stage, values in latencies.items()}
            for index in range(1, 6):
                trial = root / f"trial-{index}"
                trial.mkdir()
                write_json(trial / "trial.json", dict(trial=index, profile_sha256=digest,
                    client_status=dict(warmup=0, measurement=1), environment_matched=True,
                    six_services_exited_gracefully=True, perf_collected=True))
                (trial / "measurement.perf.csv").write_text("100,nsec,task-clock:u,100,100.00\n")
                with (trial / "service-resources.csv").open("w") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(("stage", "monotonic_ns", "role", "pid", "start_ticks", "cpu_time_ns", "rss_bytes"))
                    for stage in ("idle", "measurement"):
                        for tick in (1, 2):
                            for pid, role in enumerate(("auth", "storage", "gateway", "lobby", "room-a", "room-b"), 20):
                                writer.writerow((stage, tick * 1000, role, pid, 1100, tick * 10, tick * 2048))
                for stage, count in (("warmup", 5), ("measurement", 2)):
                    directory = trial / stage
                    directory.mkdir()
                    plan = dict(spec=spec, arrivals=[dict(cohort=slot, offset_ns=slot * 60_000_000_000)
                                                     for slot in range(count)])
                    plan_hash = fingerprint(plan)
                    write_json(directory / "plan.json", dict(plan=plan, sha256=plan_hash))
                    measured = stage == "measurement"
                    summary = dict(plan_sha256=plan_hash, planned_cohorts=count, terminal_cohorts=count,
                                   states={"passed": 1, "business_failed": 1} if measured else {"passed": count},
                                   passed=not measured, origin_ns=100, admission_window_end_ns=count * 60_000_000_000 + 100,
                                   elapsed_ns=count * 60_000_000_000 + 200, request_outcomes=outcomes,
                                   physical_samples=4, sample_loss=0, measured_cohorts_per_second=1/60,
                                   arrival_rate_error_fraction=0, worst_input_arrival_error_fraction=0,
                                   process_cpu_fraction_of_one_core=0.01, shared_host_cpu_busy_fraction=0.02,
                                   client_peak_rss_bytes=4196, successful_scenario_latency_ns=by_scenario,
                                   scenarios={stage: dict(succeeded=1) for stage in SCENARIOS})
                    records = [dict(cohort=slot, state="passed") for slot in range(count)]
                    if measured:
                        records[0]["result"] = dict(samples=dict(rows=1), milestone_latency_ns=latencies)
                        records[1].update(state="business_failed", result=dict(samples=dict(rows=3),
                                                                             milestone_latency_ns={}))
                        for slot, requests in enumerate((events[:1], events[1:])):
                            child = directory / str(slot)
                            child.mkdir()
                            (child / "requests.jsonl").write_text("".join(canonical(row) + "\n" for row in requests))
                        summary["hdr"] = write_latency_histograms(events, directory / "hdr", summary["elapsed_ns"],
                            HdrHistogram, HistogramLogWriter, scenario_latencies=latencies)
                    (directory / "cohorts.jsonl").write_text("".join(canonical(row) + "\n" for row in records))
                    write_json(directory / "summary.json", summary)
            output = root / "analysis"
            checked = summarize(root, output)
            self.assertEqual(checked["raw_outcomes"], {key: 5 for key in outcomes})
            self.assertEqual(checked["transport_timeouts"], 5)
            self.assertEqual(checked["business_timeouts"], 5)
            self.assertEqual(checked["not_sent_deadline"], 5)
            self.assertEqual(checked["failed_variance_gates"], [])
            self.assertEqual(checked["valid_perf_trial_count"], 5)
            self.assertEqual(checked["trials"][0]["service_cpu_and_rss"]["measurement"]["lobby"]["peak_rss_bytes"], 4096)
            with (output / "trial-1-requests.csv").open() as stream:
                self.assertEqual([row["outcome"] for row in csv.DictReader(stream)], list(outcomes))
            broken = root / "trial-4/measurement/1/requests.jsonl"
            broken.write_text("".join(canonical(row) + "\n" for row in events[1:-1]))
            with self.assertRaisesRegex(LoadError, "raw_cohort_request_count"):
                summarize(root, root / "broken")


if __name__ == "__main__":
    unittest.main(verbosity=2)

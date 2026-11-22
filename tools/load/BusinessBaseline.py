#!/usr/bin/env python3
"""Reconcile five business baseline trials with the raw requests, CSV and HDR."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys

from BusinessLoad import (HDR_MAX_LATENCY_NS, HDR_SIGNIFICANT_DIGITS, SAMPLE_FIELDS,
                          SCENARIOS, LoadError, canonical, exclusive_text, percentiles, require)

WARMUP_NS = 300_000_000_000
TRIAL_COUNT = 5
CV_LIMIT_PERCENT = 5
TIMEOUT_CODE = 1004


def read(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def artifact(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return {"path": str(path.resolve()), "sha256": digest.hexdigest()}


def fingerprint(data):
    return hashlib.sha256(canonical(data).encode()).hexdigest()


def write_json(path, data):
    with exclusive_text(path) as stream:
        json.dump(data, stream, allow_nan=False, indent=2, sort_keys=True)
        stream.write("\n")


def series_stats(values):
    require(len(values) == TRIAL_COUNT, "need_five_trials")
    observed = [value for value in values if value is not None]
    mean = statistics.fmean(observed) if observed else None
    cv = None
    if len(observed) == TRIAL_COUNT and mean is not None and mean > 0:
        cv = statistics.stdev(observed) / mean * 100
    return dict(values=values, mean=mean, sample_cv_percent=cv,
                within_five_percent=cv is not None and cv <= CV_LIMIT_PERCENT)


def terminal_rows(directory, summary, expected):
    with (directory / "cohorts.jsonl").open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream]
    cohort_state = Counter(row["state"] for row in rows)
    require(len(rows) == expected and {row["cohort"] for row in rows} == set(range(expected))
            and summary["terminal_cohorts"] == expected and cohort_state == summary["states"],
            "terminal_cohort_mismatch")
    return rows


def check_hdr(directory, summary, reply_count):
    from hdrh.histogram import HdrHistogram
    from hdrh.log import HistogramLogReader

    series = summary["hdr"]["series"]
    require(series["due-reply"]["count"] == reply_count, "hdr_reply_count")
    for name in SCENARIOS:
        require(series[f"scenario-{name}"]["count"] == summary["scenarios"][name]["succeeded"],
                "hdr_scenario_count")

    logs = {}
    for name, info in series.items():
        if not info["count"]:
            require(info["path"] is None, "empty_hdr_has_file")
            continue
        expected = directory / "hdr" / f"{name}.hlog"
        require(expected.resolve() == (directory / info["path"]).resolve(), "hdr_path")
        reference = HdrHistogram(1, HDR_MAX_LATENCY_NS, HDR_SIGNIFICANT_DIGITS)
        reader = HistogramLogReader(str(expected), reference)
        try:
            histogram = reader.get_next_interval_histogram()
            require(histogram is not None and histogram.get_total_count() == info["count"]
                    and reader.get_next_interval_histogram() is None, "hdr_sample_count")
        finally:
            reader.close()
        logs[name] = artifact(expected)
    return logs


def export_requests(directory, rows, summary, output):
    counts = Counter()
    replies = transport_timeouts = business_timeouts = unsent_deadline = 0
    stems = ["cohort", *sorted(SAMPLE_FIELDS)]
    with exclusive_text(output) as target:
        writer = csv.DictWriter(target, stems, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            if "result" not in row:
                continue
            cohort_count = 0
            trace = directory / str(row["cohort"]) / "requests.jsonl"
            with trace.open(encoding="utf-8") as source:
                for line in source:
                    request = json.loads(line)
                    label = request["outcome"]
                    counts[label] += 1
                    cohort_count += 1
                    replies += request.get("reply_received_ns") is not None
                    transport_timeouts += label == "transport_timeout"
                    business_timeouts += label == "business_error" and request.get("code") == TIMEOUT_CODE
                    unsent_deadline += label == "not_sent_deadline"
                    writer.writerow(dict(request, cohort=row["cohort"]))
            require(cohort_count == row["result"]["samples"]["rows"], "raw_cohort_request_count")
    total = sum(counts.values())
    require(total == summary["physical_samples"] and counts == summary["request_outcomes"]
            and summary["sample_loss"] == 0, "raw_request_count")
    return dict(total_requests=total, failed_requests=total - counts["ok"], outcomes=dict(counts),
                error_fraction=(total - counts["ok"]) / total if total else None,
                replies=replies, transport_timeouts=transport_timeouts, business_timeouts=business_timeouts,
                not_sent_deadline=unsent_deadline, csv=artifact(output))


def check_plan(directory, workload, stage, expected):
    document = read(directory / "plan.json")
    plan = document["plan"]
    require(document["sha256"] == fingerprint(plan), "plan_hash")
    require(plan["spec"] == workload[stage], "scenario_changed")
    require(len(plan["arrivals"]) == expected and all(
        row["cohort"] == index and row["offset_ns"] == index * workload["period_ms"] * 1_000_000
        for index, row in enumerate(plan["arrivals"])), "schedule_changed")
    return document["sha256"]


def resource_metrics(path):
    roles = ("auth", "storage", "lobby", "gateway", "room-a", "room-b")
    phases = {stage: {role: [] for role in roles} for stage in ("idle", "measurement")}
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            stage, role = row["stage"], row["role"]
            if stage in phases and role in roles:
                phases[stage][role].append(tuple(int(row[key]) for key in (
                    "pid", "start_ticks", "monotonic_ns", "cpu_time_ns", "rss_bytes")))
    result = {}
    for stage, collected in phases.items():
        metrics = {}
        for role, samples in collected.items():
            require(len(samples) >= 2 and len({sample[:2] for sample in samples}) == 1,
                    "incomplete_service_resource_window")
            times = [sample[2] for sample in samples]
            cpu = [sample[3] for sample in samples]
            require(all(earlier < later for earlier, later in zip(times, times[1:]))
                    and cpu == sorted(cpu), "invalid_service_resource_clock")
            metrics[role] = dict(samples=len(samples), peak_rss_bytes=max(sample[4] for sample in samples),
                                 cpu_fraction_of_one_core=(cpu[-1] - cpu[0]) / (times[-1] - times[0]))
        result[stage] = metrics
    return result


def perf_task_clock(path, collected):
    if not collected:
        return None
    with path.open(newline="", encoding="utf-8") as stream:
        rows = [row for row in csv.reader(stream) if len(row) >= 3 and row[2] == "task-clock:u"]
    require(len(rows) == 1, "perf_task_clock_missing")
    number = float(rows[0][0])
    require(math.isfinite(number) and number >= 0, "invalid_perf_task_clock")
    return {"value": number, "unit": rows[0][1] or "perf-native unit; see raw line"}


def summarize_trial(root, index, manifest, report_dir):
    directory = root / f"trial-{index}"
    meta = read(directory / "trial.json")
    profile = manifest["profile"]
    require(meta["trial"] == index and meta["profile_sha256"] == manifest["profile_sha256"]
            and meta["environment_matched"] and meta["six_services_exited_gracefully"],
            "trial_provenance")
    workload = profile["workload"]
    warmup = directory / "warmup"
    measure = directory / "measurement"
    for folder, stage, planned in (
        (warmup, "warmup", workload["warmup_cohorts"]),
        (measure, "measurement", workload["measurement_cohorts"]),
    ):
        summary = read(folder / "summary.json")
        require(summary["plan_sha256"] == check_plan(folder, workload, stage, planned)
                and summary["planned_cohorts"] == planned, "summary_plan")
        require((meta["client_status"][stage] == 0) == summary["passed"]
                and meta["client_status"][stage] in (0, 1), "client_exit_mismatch")
    warm = read(warmup / "summary.json")
    require(warm["admission_window_end_ns"] - warm["origin_ns"] >= WARMUP_NS
            and warm["elapsed_ns"] >= WARMUP_NS, "warmup_too_short")
    terminal_rows(warmup, warm, workload["warmup_cohorts"])
    summary = read(measure / "summary.json")
    rows = terminal_rows(measure, summary, workload["measurement_cohorts"])
    raw = export_requests(measure, rows, summary, report_dir / f"trial-{index}-requests.csv")
    durations = {name: [] for name in SCENARIOS}
    for row in rows:
        if "result" in row:
            for name, values in row["result"]["milestone_latency_ns"].items():
                require(all(type(value) is int and value >= 0 for value in values), "invalid_milestone")
                durations[name].extend(values)
    latency = {key: percentiles(values) for key, values in durations.items()}
    require(latency == summary["successful_scenario_latency_ns"], "scenario_latency_mismatch")
    require(summary["elapsed_ns"] > 0, "nonpositive_run_time")
    successful = summary["states"].get("passed", 0)
    resource_path = directory / "service-resources.csv"
    perf_path = directory / "measurement.perf.csv"
    return dict(trial=index, source=artifact(directory / "trial.json"), phase_plan_sha256=summary["plan_sha256"],
                warmup_ns=warm["admission_window_end_ns"] - warm["origin_ns"], warmup_passed=warm["passed"],
                warmup_outcomes=warm["request_outcomes"], warmup_states=warm["states"],
                elapsed_ns=summary["elapsed_ns"], successful_cohorts=successful,
                completed_cohorts_per_second=successful * 1_000_000_000 / summary["elapsed_ns"],
                first_login_frames_per_second=summary["measured_cohorts_per_second"],
                arrival_rate_error_fraction=summary["arrival_rate_error_fraction"],
                input_rate_error_fraction=summary["worst_input_arrival_error_fraction"],
                client_cpu_fraction_of_one_core=summary["process_cpu_fraction_of_one_core"],
                shared_host_cpu_busy_fraction=summary["shared_host_cpu_busy_fraction"],
                client_peak_rss_bytes=summary["client_peak_rss_bytes"],
                scenario_latency_ns=latency, scenarios=summary["scenarios"], cohort_states=summary["states"],
                client_passed=summary["passed"], raw=raw, hdr=check_hdr(measure, summary, raw["replies"]),
                resources=artifact(resource_path), service_cpu_and_rss=resource_metrics(resource_path),
                perf=artifact(perf_path), perf_task_clock=perf_task_clock(perf_path, meta["perf_collected"]),
                perf_collected=meta["perf_collected"])


def aggregate(trials):
    require(len(trials) == TRIAL_COUNT, "need_five_trials")
    metrics = {"completed_cohorts_per_second": series_stats(
        [trial["completed_cohorts_per_second"] for trial in trials])}
    for stage in SCENARIOS:
        for percentile in ("p50", "p95", "p99"):
            metrics[f"{stage}_{percentile}_ns"] = series_stats([
                trial["scenario_latency_ns"][stage][percentile] for trial in trials])
    totals = Counter()
    for trial in trials:
        totals.update(trial["raw"]["outcomes"])
    return dict(statistics=metrics, failed_variance_gates=[
        name for name, value in metrics.items() if not value["within_five_percent"]],
        all_trials_observed=len(trials), raw_outcomes=dict(totals),
        transport_timeouts=sum(trial["raw"]["transport_timeouts"] for trial in trials),
        business_timeouts=sum(trial["raw"]["business_timeouts"] for trial in trials),
        not_sent_deadline=sum(trial["raw"]["not_sent_deadline"] for trial in trials))


def summarize(root, output):
    manifest = read(root / "manifest.json")
    require(manifest["version"] == 1 and manifest["trial_count"] == TRIAL_COUNT
            and manifest["profile_sha256"] == fingerprint(manifest["profile"]), "manifest_identity")
    output.mkdir(mode=0o700, parents=True)
    trials = [summarize_trial(root, index, manifest, output) for index in range(1, TRIAL_COUNT + 1)]
    require(len({trial["phase_plan_sha256"] for trial in trials}) == 1, "different_measurement_plans")
    verdict = aggregate(trials)
    result = dict(manifest=artifact(root / "manifest.json"), trials=trials, **verdict,
                  valid_perf_trial_count=sum(trial["perf_collected"] for trial in trials),
                  valid_warmup_trial_count=sum(trial["warmup_passed"] for trial in trials),
                  needs_variance_explanation=bool(verdict["failed_variance_gates"]))
    write_json(output / "baseline.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        report = summarize(args.run.resolve(), args.output.resolve())
    except (LoadError, OSError, ValueError, KeyError, ImportError) as error:
        print(f"baseline artifact error: {error}", file=sys.stderr)
        return 2
    print(canonical(dict(trials=report["all_trials_observed"],
                         variance_gates=report["failed_variance_gates"])))
    return int(report["needs_variance_explanation"]
               or report["valid_perf_trial_count"] != TRIAL_COUNT
               or report["valid_warmup_trial_count"] != TRIAL_COUNT)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Reconcile an ordered business load staircase and bound its safe capacity."""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field
from http.client import HTTPConnection
import json
import math
import os
from pathlib import Path
import re
import sys
import time

from BusinessBaseline import artifact, check_hdr, fingerprint, read, terminal_rows, write_json
from BusinessCapacitySlo import MINIMUM_GOOD, capture as capture_slos, summarize as summarize_slos
from BusinessCohortLoad import MAX_COHORTS, MAX_COHORT_PERIOD_MS, inspect_requests, make_plan
from BusinessLoad import LoadError, SCENARIOS, SECOND, Spec, percentiles, require

MIN_RUNG_NS = 600 * SECOND
ROLES = ("auth", "storage", "gateway", "lobby", "room-a", "room-b")
QUEUE_ROLES = frozenset(("auth", "lobby", "room-a", "room-b"))
TERMINAL_STATES = frozenset(("passed", "business_failed", "not_launched_late", "not_launched_busy"))
GAUGES = frozenset(("queue_depth", "queue_capacity", "data_queue_depth", "control_queue_depth",
                    "workers_busy", "workers_capacity", "rpc_active", "rpc_peers", "metrics_saturated"))
MAX_METRICS_BYTES = 16 * 1024
GAUGE_SAMPLE = re.compile(r'arena_([a-z_]+)\{service="([a-z]+)"\} (\d+)')


@dataclass(frozen=True)
class Plateau:
    name: str
    period_ms: int
    cohorts: int

    def __post_init__(self):
        require(isinstance(self.name, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", self.name),
                "plateau_name")
        require(type(self.period_ms) is int and self.period_ms >= 10
                and type(self.cohorts) is int and 1 <= self.cohorts <= MAX_COHORTS, "plateau_range")
        require(self.duration_ns >= MIN_RUNG_NS, "plateau_under_ten_minutes")

    @property
    def period_ns(self):
        return self.period_ms * 1_000_000

    @property
    def duration_ns(self):
        return self.cohorts * self.period_ns

    @property
    def planned_rate(self):
        return SECOND / self.period_ns


@dataclass(frozen=True)
class Limits:
    scenario_p99_ns: dict
    max_failed_cohort_fraction: float
    max_arrival_error_fraction: float
    max_client_cpu_cores: float
    max_observation_gap_ns: int
    controlled_error_codes: list
    required_runtime_slos: list = field(default_factory=list)

    def __post_init__(self):
        require(set(self.scenario_p99_ns) == set(SCENARIOS)
                and all(type(value) is int and value > 0 for value in self.scenario_p99_ns.values()),
                "scenario_p99_limits")
        require(all(type(value) in (int, float) and 0 <= value < 1 for value in (
            self.max_failed_cohort_fraction, self.max_arrival_error_fraction)), "fraction_limits")
        require(type(self.max_client_cpu_cores) in (int, float) and math.isfinite(self.max_client_cpu_cores)
                and self.max_client_cpu_cores > 0 and type(self.max_observation_gap_ns) is int
                and 0 < self.max_observation_gap_ns < MIN_RUNG_NS, "observation_limits")
        require(isinstance(self.controlled_error_codes, list)
                and all(type(code) is int and code > 0 for code in self.controlled_error_codes),
                "controlled_error_codes")
        required = self.required_runtime_slos
        require(isinstance(required, list)
                and all(isinstance(name, str) and name in MINIMUM_GOOD for name in required)
                and len(set(required)) == len(required), "required_runtime_slos")


def records(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)



def parse_gauges(text, service):
    """Read the bounded, service-labelled gauges from a worker health listener."""
    values = {}
    for line in text.splitlines():
        match = GAUGE_SAMPLE.fullmatch(line)
        if match and match[1] in GAUGES:
            name, label, value = match.groups()
            require(label == service and name not in values, "metrics_service_or_duplicate")
            values[name] = int(value)
    require(values.pop("metrics_saturated", None) == 0, "metrics_saturation_or_unavailable")
    return values


def observe_service(role, pid, port):
    """Capture a single observation from a pinned local process and its health port."""
    require(role in ROLES and type(pid) is int and pid > 0
            and type(port) is int and 0 < port <= 65535, "observation_target")
    stat = Path(f"/proc/{pid}/stat")

    def process_fields():
        return stat.read_text().rsplit(") ", 1)[1].split()

    before = process_fields()
    connection = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        connection.request("GET", "/metrics")
        response = connection.getresponse()
        payload = response.read(MAX_METRICS_BYTES + 1)
        require(response.status == 200 and len(payload) <= MAX_METRICS_BYTES, "metrics_response")
    finally:
        connection.close()
    fields = process_fields()
    require(before[19] == fields[19] and fields[0] != "Z", "service_process_changed")
    service = "room" if role.startswith("room-") else role
    timestamp = time.monotonic_ns()
    text = payload.decode("ascii")
    gauges = parse_gauges(text, service)
    counters = capture_slos(text, service)
    if counters is not None:
        gauges["slo_counters"] = counters
    return dict(role=role, pid=pid, monotonic_ns=timestamp, start_ticks=int(fields[19]),
                cpu_time_ns=(int(fields[11]) + int(fields[12])) * SECOND // os.sysconf("SC_CLK_TCK"),
                rss_bytes=int(fields[21]) * os.sysconf("SC_PAGE_SIZE"), **gauges)


def observations(path, origin, end, max_gap):
    """Verify continuous process and queue observations across the offered interval."""
    by_role = {role: [] for role in ROLES}
    for row in records(path):
        require(row["role"] in by_role, "observation_role")
        values = [row[key] for key in ("monotonic_ns", "pid", "start_ticks", "cpu_time_ns", "rss_bytes")]
        require(all(type(value) is int and value >= 0 for value in values) and row["pid"] > 0,
                "observation_value")
        by_role[row["role"]].append(row)

    results = {}
    for role, rows in by_role.items():
        times = [row["monotonic_ns"] for row in rows]
        require(len(rows) >= 2 and times[0] <= origin <= end <= times[-1]
                and all(left < right for left, right in zip(times, times[1:])), "observation_order")
        before = bisect_right(times, origin) - 1
        after = bisect_left(times, end) + 1
        rows, times = rows[before:after], times[before:after]
        require(all(right - left <= max_gap for left, right in zip(times, times[1:])),
                "observation_coverage")
        identities = {(row["pid"], row["start_ticks"]) for row in rows}
        cpu = [row["cpu_time_ns"] for row in rows]
        require(len(identities) == 1 and cpu == sorted(cpu), "service_process_changed")
        result = dict(pid=rows[0]["pid"], start_ticks=rows[0]["start_ticks"], samples=len(rows),
                      cpu_cores=(cpu[-1] - cpu[0]) / (times[-1] - times[0]),
                      peak_rss_bytes=max(row["rss_bytes"] for row in rows))
        if role in QUEUE_ROLES:
            depth = [row["queue_depth"] for row in rows]
            capacity = [row["queue_capacity"] for row in rows]
            require(all(type(value) is int and value >= 0 for value in depth)
                    and all(type(value) is int and value > 0 for value in capacity)
                    and len(set(capacity)) == 1, "queue_observation")
            require(all(value <= capacity[0] for value in depth), "queue_capacity_exceeded")
            result.update(queue_capacity=capacity[0], peak_queue_depth=max(depth),
                          queue_at_start=depth[0], queue_at_end=depth[-1],
                          peak_queue_fraction=max(depth) / capacity[0])
        for key in ("data_queue_depth", "control_queue_depth", "rpc_active", "workers_busy"):
            values = [row.get(key) for row in rows]
            if any(value is not None for value in values):
                require(all(type(value) is int and value >= 0 for value in values), "partial_gauge_series")
                result[f"peak_{key}"] = max(values)
        if "peak_workers_busy" in result:
            capacity = {row.get("workers_capacity") for row in rows}
            require(len(capacity) == 1 and all(type(value) is int and value > 0 for value in capacity),
                    "worker_capacity")
            result["workers_capacity"] = capacity.pop()
            require(result["peak_workers_busy"] <= result["workers_capacity"], "worker_capacity_exceeded")
        slos = summarize_slos(rows, origin, end)
        if slos is not None:
            result["runtime_slos"] = slos
        results[role] = result
    return results


def reconcile_workload(directory, plateau, limits, spec):
    summary = read(directory / "summary.json")
    origin, end = summary["origin_ns"], summary["admission_window_end_ns"]
    require(end - origin == plateau.duration_ns and summary["elapsed_ns"] >= plateau.duration_ns,
            "plateau_duration_mismatch")
    document = read(directory / "plan.json")
    expected = make_plan(spec, plateau.cohorts, plateau.period_ns)
    plan_sha = fingerprint(expected)
    require(document["plan"] == expected and document["sha256"] == plan_sha
            and summary["plan_sha256"] == plan_sha and summary["planned_cohorts"] == plateau.cohorts,
            "plateau_plan_mismatch")
    rows = terminal_rows(directory, summary, plateau.cohorts)
    latencies = {name: [] for name in SCENARIOS}
    samples, outcomes = Counter(), Counter()
    errors, input_statuses = Counter(), Counter()
    sends = replies = 0
    for row in rows:
        due = origin + row["cohort"] * plateau.period_ns
        state, result = row["state"], row.get("result")
        require(row["due_ns"] == due and row["seen_ns"] >= due and state in TERMINAL_STATES,
                "cohort_timing")
        require((result is not None) == (state in ("passed", "business_failed")), "cohort_result")
        first_send = None
        for request in inspect_requests(directory, (row,), spec.input_events, samples):
            outcome = request["outcome"]
            outcomes[outcome] += 1
            replies += request.get("reply_received_ns") is not None
            if outcome == "business_error":
                errors[request["code"]] += 1
            if outcome == "input_rejected":
                input_statuses[request["input_status"]] += 1
            if request["phase"] == "login" and first_send is None:
                first_send = request.get("write_completed_ns")
        if result is None:
            continue
        require(result["passed"] == (state == "passed"), "cohort_result")
        require(first_send == result["samples"]["first_login_frame_write_ns"], "first_offer_mismatch")
        if first_send is not None and due <= first_send < due + plateau.period_ns:
            sends += 1
        for name, values in result["milestone_latency_ns"].items():
            require(all(type(value) is int and value >= 0 for value in values), "scenario_latency")
            latencies[name].extend(values)

    require(sends == summary["first_login_frames_in_assigned_slots"]
            and outcomes == summary["request_outcomes"] and summary["sample_loss"] == 0
            and samples["physical_rows"] == summary["physical_samples"]
            and samples["inputs_not_armed"] == summary["planned_inputs_not_armed"]
            and samples["inputs_sampled"] == summary["planned_inputs_sampled"]
            and samples["inputs_sampled"] + samples["inputs_not_armed"] == plateau.cohorts * spec.input_events,
            "plateau_raw_samples")
    latency = {name: percentiles(values) for name, values in latencies.items()}
    require(latency == summary["successful_scenario_latency_ns"], "plateau_latency_mismatch")
    histograms = check_hdr(directory, summary, replies)

    passed = summary["states"].get("passed", 0)
    generator_cpu = summary["process_cpu_fraction_of_one_core"]
    require(type(generator_cpu) in (int, float) and math.isfinite(generator_cpu)
            and generator_cpu >= 0, "generator_cpu")
    arrival_error = (plateau.cohorts - sends) / plateau.cohorts
    generator_reasons = []
    if arrival_error > limits.max_arrival_error_fraction:
        generator_reasons.append("offered_rate_miss")
    if generator_cpu > limits.max_client_cpu_cores:
        generator_reasons.append("client_cpu_limit")
    if summary["states"].get("not_launched_busy", 0):
        generator_reasons.append("client_inflight_limit")
    if summary["states"].get("not_launched_late", 0):
        generator_reasons.append("client_scheduler_late")

    failure_fraction = (plateau.cohorts - passed) / plateau.cohorts
    breaches = ["failed_cohorts"] if failure_fraction > limits.max_failed_cohort_fraction else []
    missing = []
    for name in SCENARIOS:
        p99 = latency[name]["p99"]
        if p99 is None:
            missing.append(name)
        elif p99 > limits.scenario_p99_ns[name]:
            breaches.append(f"{name}_p99")
    unclassified_errors = sum(count for code, count in errors.items()
                              if code not in limits.controlled_error_codes)
    unchecked_outcomes = sum(count for outcome, count in outcomes.items()
                             if outcome not in ("ok", "business_error"))
    return dict(name=plateau.name, origin_ns=origin, end_ns=end, plan_sha256=plan_sha,
                planned_cohorts_per_second=plateau.planned_rate,
                measured_offered_cohorts_per_second=sends * SECOND / plateau.duration_ns,
                completed_cohorts_per_second=passed * SECOND / summary["elapsed_ns"],
                arrival_error_fraction=arrival_error, generator_cpu_cores=generator_cpu,
                shared_host_cpu_fraction=summary["shared_host_cpu_busy_fraction"],
                generator_limitations=generator_reasons, failed_cohort_fraction=failure_fraction,
                slo_breaches=breaches, missing_latency_scenarios=missing,
                scenario_latency_ns=latency, request_outcomes=dict(outcomes),
                business_error_codes=dict(errors), input_rejection_statuses=dict(input_statuses), histograms=histograms,
                uncontrolled_request_outcomes=unclassified_errors + unchecked_outcomes,
                summary=artifact(directory / "summary.json"), cohorts=artifact(directory / "cohorts.jsonl"))


def boundary(rungs):
    """Only a continuous bracket of valid steps can identify the first SLO breach."""
    last_passing = None
    for rung in rungs:
        if rung["generator_limitations"]:
            return dict(status="inconclusive_generator", first_unverified_rung=rung["name"])
        measured = rung["measured_offered_cohorts_per_second"]
        if last_passing and measured <= last_passing["measured_offered_cohorts_per_second"]:
            return dict(status="inconclusive_offered_order", first_unverified_rung=rung["name"])
        if rung["slo_breaches"]:
            if last_passing is None:
                return dict(status="lower_bracket_missing", first_breach=rung["name"])
            measured_pass = last_passing["measured_offered_cohorts_per_second"]
            return dict(status="bracketed", last_passing=last_passing["name"], first_breach=rung["name"],
                        measured_pass_cohorts_per_second=measured_pass,
                        measured_breach_cohorts_per_second=measured,
                        safe_ceiling_cohorts_per_second=min(measured_pass, 0.70 * measured),
                        candidate_saturation_roles=[role for role, stats in rung["services"].items()
                                                    if stats.get("peak_queue_fraction") == 1
                                                    or ("workers_capacity" in stats and
                                                        stats["peak_workers_busy"] == stats["workers_capacity"])])
        if rung.get("missing_required_runtime_slos"):
            return dict(status="inconclusive_runtime_slos", first_unverified_rung=rung["name"])
        if rung["missing_latency_scenarios"]:
            return dict(status="inconclusive_latency", first_unverified_rung=rung["name"])
        last_passing = rung
    return dict(status="no_breach_observed", last_passing=last_passing["name"] if last_passing else None)


def validate_plan(plan):
    require(plan["version"] == 1, "capacity_plan_version")
    limits = Limits(**plan["limits"])
    spec = Spec(**plan["workload"])
    plateaus = [Plateau(**entry) for entry in plan["rungs"]]
    require(all(p.period_ms <= MAX_COHORT_PERIOD_MS for p in plateaus), "staircase_period_range")
    require(len(plateaus) >= 2 and len({p.name for p in plateaus}) == len(plateaus)
            and all(left.period_ms > right.period_ms for left, right in zip(plateaus, plateaus[1:])),
            "staircase_order")

    return limits, spec, plateaus


def with_runtime_slos(rung, services, limits):
    observed = {role: stats.get("runtime_slos", {}) for role, stats in services.items()}
    alerts = [dict(role=role, metric=metric) for role, metrics in observed.items()
              for metric, summary in metrics.items() if summary["status"] == "alert"]
    required = limits.required_runtime_slos
    measured = {metric for metrics in observed.values() for metric, summary in metrics.items()
                if summary["status"] != "insufficient_samples"}
    missing = set(required) - measured
    if any(not metrics for metrics in observed.values()):
        missing.update(required)
    breaches = [f'{alert["role"]}:{alert["metric"]}' for alert in alerts if alert["metric"] in required]
    return dict(rung, runtime_slo_alerts=alerts, missing_required_runtime_slos=sorted(missing),
                slo_breaches=rung["slo_breaches"] + breaches)


def analyze_plateau(directory, plateau, limits, spec):
    rung = reconcile_workload(directory, plateau, limits, spec)
    path = directory / "observations.jsonl"
    resources = observations(path, rung["origin_ns"], rung["end_ns"], limits.max_observation_gap_ns)
    return dict(with_runtime_slos(rung, resources, limits), services=resources, observations=artifact(path))


def summarize(root):
    manifest_path = root / "capacity-plan.json"
    saved = read(manifest_path)
    plan = saved["plan"]
    require(fingerprint(plan) == saved["sha256"], "capacity_plan_identity")
    limits, spec, plateaus = validate_plan(plan)

    results = []
    identity = None
    for plateau in plateaus:
        directory = root / plateau.name
        if not directory.exists():
            break
        rung = analyze_plateau(directory, plateau, limits, spec)
        current = {role: (stats["pid"], stats["start_ticks"]) for role, stats in rung["services"].items()}
        require(identity is None or identity == current, "staircase_service_changed")
        identity = current
        if results:
            require(results[-1]["end_ns"] <= rung["origin_ns"], "overlapping_plateaus")
        results.append(rung)

    prefix = len(results)
    require(not any((root / plateau.name).exists() for plateau in plateaus[prefix:]), "missing_middle_rung")
    return dict(plan=artifact(manifest_path), rungs=results, boundary=boundary(results),
                observed_rungs=prefix, planned_rungs=len(plateaus),
                pending_verification=["continuous_recovery", "safe_capacity_rerun", "limiting_resource_attribution"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        write_json(args.output, summarize(args.run_dir))
    except (ImportError, LoadError, OSError, ValueError, TypeError, KeyError) as error:
        print(f"capacity report: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

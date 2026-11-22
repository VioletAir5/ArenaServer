#!/usr/bin/env python3
"""Schedule bounded two-bot business journeys against prepared loopback services.

The private accounts manifest lists two distinct accounts per journey in plan order.
Prepare compatible ratings for each pair and keep simultaneously queued pairs in
separate MMR bands so the journey can verify the expected public roster.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import resource
import sys
import time

from BusinessLoad import (Choices, Driver, LoadError, Recorder, SCENARIOS, SECOND, Spec, canonical,
                          exclusive_text, load_accounts, percentiles, require, wait_until,
                          write_latency_histograms)

MAX_COHORTS = 20000
MAX_INFLIGHT = 64
MAX_COHORT_PERIOD_MS = 60000


def make_plan(spec, cohorts, period_ns):
    rng = Choices(spec.seed)
    return dict(version=1, algorithm="splitmix64-v1", spec=asdict(spec),
                arrivals=[dict(cohort=index, seed=rng.next(), offset_ns=index * period_ns)
                          for index in range(cohorts)])


def schedule(arrivals, origin, period_ns, max_inflight, submit, now_ns, sleep, *, transition=None):
    """Submit by monotonic time and give each planned slot one terminal outcome."""
    active = {}
    for entry in arrivals:
        due = origin + entry["offset_ns"]
        delay = due - now_ns()
        while delay > 0:
            sleep(delay / SECOND)
            delay = due - now_ns()
        completed = [key for key, (_, future) in active.items() if future.done()]
        for key in completed:
            row, future = active.pop(key)
            yield dict(row, **future.result())
        seen = now_ns()
        if transition is not None and entry["offset_ns"] == transition[0]:
            transition[1](due, seen, tuple(active))
        row = dict(entry, due_ns=due, seen_ns=seen)
        if seen >= due + entry.get("period_ns", period_ns):
            yield dict(row, state="not_launched_late")
        elif len(active) == max_inflight:
            yield dict(row, state="not_launched_busy")
        else:
            active[entry["cohort"]] = row, submit(entry, due)
    for row, future in active.values():
        yield dict(row, **future.result())


def run_cohort(port, accounts, spec, directory, due):
    directory.mkdir(mode=0o700)
    with exclusive_text(directory / "requests.jsonl") as output:
        result = Driver(port, accounts, spec, Recorder(output), launch_due_ns=due).run()
        output.flush()
        os.fsync(output.fileno())
    return dict(state="passed" if result["passed"] else "business_failed", result=result)


def host_cpu():
    with Path("/proc/stat").open() as stream:
        fields = stream.readline().split()
    require(len(fields) >= 9 and fields[0] == "cpu", "host_cpu_fields")
    ticks = list(map(int, fields[1:9]))
    idle = ticks[3] + ticks[4]
    return sum(ticks) - idle, sum(ticks)


def inspect_requests(directory, terminals, input_events, counts):
    """Read the physical trace back and reconcile its sample and input counts."""
    for row in terminals:
        if "result" not in row:
            counts["inputs_not_armed"] += input_events
            continue
        result = row["result"]
        path = directory / str(row["cohort"]) / "requests.jsonl"
        samples, events = 0, set()
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                sample = json.loads(line)
                samples += 1
                if sample["phase"] == "inputs":
                    event = sample["event"]
                    require(0 <= event < input_events and event not in events, "input_sample_identity")
                    events.add(event)
                yield sample
        require(samples == result["samples"]["rows"] and len(events) == result["armed_input_events"],
                "sample_reconciliation")
        require(events == set(range(result["armed_input_events"])), "input_sample_set")
        counts["physical_rows"] += samples
        counts["inputs_sampled"] += len(events)
        counts["inputs_not_armed"] += input_events - len(events)


def run(args, spec, hdr_types):
    require(1 <= args.port <= 65535, "port_bound")
    require(1 <= args.cohorts <= MAX_COHORTS and 1 <= args.inflight <= MAX_INFLIGHT
            and 10 <= args.period_ms <= MAX_COHORT_PERIOD_MS, "cohort_bound")
    accounts = load_accounts(args.accounts_file, 2 * args.cohorts)
    directory = args.report_dir
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    period_ns = args.period_ms * 1_000_000
    plan = make_plan(spec, args.cohorts, period_ns)
    digest = hashlib.sha256(canonical(plan).encode()).hexdigest()
    with exclusive_text(directory / "plan.json") as stream:
        stream.write(canonical(dict(plan=plan, sha256=digest)) + "\n")

    terminals = []
    host_started, host_ticks_started = host_cpu()
    started, cpu_started = time.monotonic_ns(), time.process_time_ns()
    origin = started + 100_000_000

    with ThreadPoolExecutor(max_workers=args.inflight, thread_name_prefix="arena-cohort") as pool, \
            exclusive_text(directory / "cohorts.jsonl") as output:
        def submit(entry, due):
            index = entry["cohort"]
            cohort_spec = Spec(entry["seed"], spec.input_events, spec.rate, spec.max_run_seconds)
            return pool.submit(run_cohort, args.port, accounts[2 * index:2 * index + 2],
                               cohort_spec, directory / str(index), due)

        for row in schedule(plan["arrivals"], origin, period_ns, args.inflight, submit,
                            time.monotonic_ns, time.sleep):
            output.write(canonical(row) + "\n")
            terminals.append(row)
        end = origin + args.cohorts * period_ns
        if time.monotonic_ns() < end:
            wait_until(end, end + SECOND, time.monotonic_ns, time.sleep)
        output.flush()
        os.fsync(output.fileno())

    stopped, cpu_stopped = time.monotonic_ns(), time.process_time_ns()
    host_stopped, host_ticks_stopped = host_cpu()
    elapsed = max(1, stopped - started)
    process_cpu = (cpu_stopped - cpu_started) / elapsed
    require(host_ticks_stopped > host_ticks_started, "host_cpu_interval")
    host_utilization = (host_stopped - host_started) / (host_ticks_stopped - host_ticks_started)
    timing = dict(planned_cohorts=args.cohorts, period_ns=period_ns, plan_sha256=digest,
                  origin_ns=origin, admission_window_end_ns=end, elapsed_ns=elapsed,
                  process_cpu_fraction_of_one_core=process_cpu, shared_host_cpu_busy_fraction=host_utilization)
    return summarize_cohorts(directory, terminals, spec, hdr_types, timing)


def summarize_cohorts(directory, terminals, spec, hdr_types, timing):
    """Reconcile one phase's physical requests and serialize its normal report."""
    cohorts, period_ns = timing["planned_cohorts"], timing["period_ns"]
    origin, end, elapsed = timing["origin_ns"], timing["admission_window_end_ns"], timing["elapsed_ns"]
    host_utilization = timing["shared_host_cpu_busy_fraction"]
    require({row["cohort"] for row in terminals} == set(range(cohorts))
            and len(terminals) == cohorts, "cohort_sample_identity")
    arrival_count = 0
    scenario_latency = {name: [] for name in SCENARIOS}
    outcomes, states, scenario_attempts = Counter(), Counter(), Counter()
    worst_input_arrival_error = 0.0
    for row in terminals:
        states[row["state"]] += 1
        if "result" not in row:
            continue
        result = row["result"]
        outcomes.update(result["samples"]["outcomes"])
        scenario_attempts.update(result["scenario_attempts"])
        first_write = result["samples"]["first_login_frame_write_ns"]
        if first_write is not None and row["due_ns"] <= first_write < row["due_ns"] + period_ns:
            arrival_count += 1
        for name, values in result["milestone_latency_ns"].items():
            scenario_latency[name].extend(values)
        for window in result["windows"]:
            worst_input_arrival_error = max(worst_input_arrival_error, window["arrival_rate_error_fraction"])

    sample_counts = Counter()
    samples = inspect_requests(directory, terminals, spec.input_events, sample_counts)
    if hdr_types:
        hdr = write_latency_histograms(samples, directory / "hdr", elapsed, *hdr_types,
                                       scenario_latencies=scenario_latency)
    else:
        for _ in samples:
            pass
        hdr = None
    require(sample_counts["physical_rows"] == sum(outcomes.values())
            and sample_counts["inputs_sampled"] + sample_counts["inputs_not_armed"] ==
            cohorts * spec.input_events, "sample_totals")
    by_scenario = {name: percentiles(values) for name, values in scenario_latency.items()}
    scenario_counts = {}
    for name, series in by_scenario.items():
        planned = cohorts * (2 if name == "login" else 1)
        attempted = scenario_attempts[name]
        succeeded = series["count"]
        require(succeeded <= attempted <= planned, "scenario_reconciliation")
        scenario_counts[name] = dict(planned=planned, attempted=attempted, succeeded=succeeded,
                                     failed=attempted - succeeded, not_started=planned - attempted)
    error = abs(cohorts - arrival_count) / cohorts
    passed = (states["passed"] == cohorts and error <= 0.02
              and worst_input_arrival_error <= 0.02 and host_utilization < 0.60
              and sample_counts["inputs_not_armed"] == 0)
    return dict(passed=passed, plan_sha256=timing["plan_sha256"], planned_cohorts=cohorts,
                terminal_cohorts=len(terminals), states=dict(states), request_outcomes=dict(outcomes),
                origin_ns=origin, admission_window_end_ns=end, elapsed_ns=elapsed,
                planned_cohorts_per_second=SECOND / period_ns,
                first_login_frames_in_assigned_slots=arrival_count,
                measured_cohorts_per_second=arrival_count * SECOND / (end - origin),
                arrival_rate_error_fraction=error, worst_input_arrival_error_fraction=worst_input_arrival_error,
                process_cpu_fraction_of_one_core=timing["process_cpu_fraction_of_one_core"],
                shared_host_cpu_busy_fraction=host_utilization,
                client_peak_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
                physical_samples=sample_counts["physical_rows"],
                planned_inputs_sampled=sample_counts["inputs_sampled"],
                planned_inputs_not_armed=sample_counts["inputs_not_armed"],
                sample_loss=0, scenarios=scenario_counts,
                successful_scenario_latency_ns=by_scenario, hdr=hdr,
                scenario_count_gate=all(series["count"] >= 10000 for series in by_scenario.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--accounts-file", type=Path, required=True)
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--cohorts", type=int, required=True)
    parser.add_argument("--period-ms", type=int, required=True)
    parser.add_argument("--inflight", type=int, required=True)
    parser.add_argument("--input-events", type=int, default=20)
    parser.add_argument("--rate", type=int, default=20, help="input frame rate per active cohort")
    parser.add_argument("--cohort-timeout", type=int, default=60)
    parser.add_argument("--hdr", action="store_true")
    args = parser.parse_args()
    try:
        hdr_types = None
        if args.hdr:
            from hdrh.histogram import HdrHistogram
            from hdrh.log import HistogramLogWriter
            hdr_types = (HdrHistogram, HistogramLogWriter)
        spec = Spec(args.seed, args.input_events, args.rate, args.cohort_timeout)
        result = run(args, spec, hdr_types)
        with exclusive_text(args.report_dir / "summary.json") as stream:
            stream.write(canonical(result) + "\n")
        print(canonical(result))
        return 0 if result["passed"] else 1
    except (ImportError, LoadError, OSError, ValueError, KeyError, TypeError):
        print(canonical(dict(passed=False, reason="configuration_or_artifact_failure")))
        return 2


if __name__ == "__main__":
    sys.exit(main())

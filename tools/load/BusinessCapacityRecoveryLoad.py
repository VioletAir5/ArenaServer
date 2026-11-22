#!/usr/bin/env python3
"""Replay one pressure plateau and one lower-rate plateau in a shared load pool."""
import argparse
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time

from BusinessBaseline import fingerprint, read, write_json
from BusinessCapacity import Plateau
from BusinessCohortLoad import MAX_INFLIGHT, host_cpu, make_plan, run_cohort, schedule, summarize_cohorts
from BusinessLoad import LoadError, Spec, canonical, exclusive_text, load_accounts, require, wait_until, SECOND


def schedule_entries(pressure, safe, spec):
    plans = [make_plan(spec, stage.cohorts, stage.period_ns) for stage in (pressure, safe)]
    entries = []
    cohort_base = time_base = 0
    for stage, plan in zip((pressure, safe), plans):
        entries.extend(dict(cohort=cohort_base + entry["cohort"], seed=entry["seed"],
                            local_cohort=entry["cohort"], local_offset_ns=entry["offset_ns"],
                            phase=stage.name, period_ns=stage.period_ns,
                            offset_ns=time_base + entry["offset_ns"]) for entry in plan["arrivals"])
        cohort_base += stage.cohorts
        time_base += stage.duration_ns
    return plans, entries


def resource_clock():
    return time.monotonic_ns(), time.process_time_ns(), *host_cpu()


def phase_timing(stage, plan, origin, start, finish):
    wall, cpu, busy, all_ticks = (end - begin for begin, end in zip(start, finish))
    require(wall > 0 and all_ticks > 0 and 0 <= busy <= all_ticks, "recovery_resource_clock")
    return dict(planned_cohorts=stage.cohorts, period_ns=stage.period_ns, plan_sha256=fingerprint(plan),
                origin_ns=origin, admission_window_end_ns=origin + stage.duration_ns,
                elapsed_ns=max(wall, stage.duration_ns), process_cpu_fraction_of_one_core=cpu / wall,
                shared_host_cpu_busy_fraction=busy / all_ticks)


def run(args, stages, spec, hdr_types):
    pressure, safe = stages
    require(1 <= args.port <= 65535 and 1 <= args.inflight <= MAX_INFLIGHT, "recovery_client_bounds")
    require(pressure.name != safe.name and pressure.period_ms < safe.period_ms, "recovery_rate_order")
    count = pressure.cohorts + safe.cohorts
    accounts = load_accounts(args.accounts_file, 2 * count)
    plans, entries = schedule_entries(pressure, safe, spec)
    args.report_dir.mkdir(mode=0o700)
    folders = {stage.name: args.report_dir / stage.name for stage in stages}
    for stage, plan in zip(stages, plans):
        folder = folders[stage.name]
        folder.mkdir(mode=0o700)
        write_json(folder / "plan.json", dict(plan=plan, sha256=fingerprint(plan)))

    terminals = {stage.name: [] for stage in stages}
    transition = {}
    started = resource_clock()
    origin = started[0] + 100_000_000
    end = origin + pressure.duration_ns + safe.duration_ns
    with ThreadPoolExecutor(max_workers=args.inflight, thread_name_prefix="arena-recovery") as pool, \
            ExitStack() as outputs:
        streams = {name: outputs.enter_context(exclusive_text(folder / "cohorts.jsonl"))
                   for name, folder in folders.items()}

        def submit(entry, due):
            index = entry["cohort"]
            cohort_spec = Spec(entry["seed"], spec.input_events, spec.rate, spec.max_run_seconds)
            folder = folders[entry["phase"]] / str(entry["local_cohort"])
            return pool.submit(run_cohort, args.port, accounts[2 * index:2 * index + 2], cohort_spec, folder, due)

        def switch(due, seen, active):
            transition.update(due_ns=due, seen_ns=seen, pressure_active_cohorts=list(active),
                              resources=resource_clock())

        for row in schedule(entries, origin, pressure.period_ns, args.inflight, submit,
                            time.monotonic_ns, time.sleep, transition=(pressure.duration_ns, switch)):
            phase = row.pop("phase")
            row["cohort"] = row.pop("local_cohort")
            row["offset_ns"] = row.pop("local_offset_ns")
            del row["period_ns"]
            terminals[phase].append(row)
            streams[phase].write(canonical(row) + "\n")
        if time.monotonic_ns() < end:
            wait_until(end, end + SECOND, time.monotonic_ns, time.sleep)
    finished = resource_clock()
    require(transition.get("due_ns") == origin + pressure.duration_ns, "recovery_transition_missing")
    switch_clock = transition.pop("resources")
    for stage, plan, start, stop, due in (
        (pressure, plans[0], started, switch_clock, origin),
        (safe, plans[1], switch_clock, finished, transition["due_ns"]),
    ):
        folder = folders[stage.name]
        timing = phase_timing(stage, plan, due, start, stop)
        summary = summarize_cohorts(folder, terminals[stage.name], spec, hdr_types, timing)
        write_json(folder / "summary.json", summary)
    write_json(args.report_dir / "cutover.json", dict(transition, inflight_limit=args.inflight))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--accounts-file", type=Path, required=True)
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--inflight", type=int, required=True)
    args = parser.parse_args()
    try:
        from hdrh.histogram import HdrHistogram
        from hdrh.log import HistogramLogWriter

        profile = read(args.profile)
        stages = (Plateau(**profile["pressure"]), Plateau(**profile["safe"]))
        run(args, stages, Spec(**profile["workload"]), (HdrHistogram, HistogramLogWriter))
    except (ImportError, KeyError, LoadError, OSError, TypeError, ValueError) as error:
        print(f"capacity recovery client: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

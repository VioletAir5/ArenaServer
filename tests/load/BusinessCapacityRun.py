#!/usr/bin/env python3
"""Run capacity plateaus against a pinned, private six-process Release stack."""
import argparse
from dataclasses import asdict, replace
from http.client import HTTPException
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

import BusinessBaselineRun as base
from BusinessBaseline import artifact, fingerprint, read, write_json
from BusinessCapacity import ROLES, analyze_plateau, boundary, observe_service, summarize, validate_plan
from BusinessCapacityRecovery import Recovery, analyze as analyze_recovery, safe_plateau
from BusinessCohortLoad import MAX_INFLIGHT
from BusinessLoad import LoadError, canonical, exclusive_text, require


class MetricsFixture(base.Fixture):
    """Uses the baseline business topology and enables passive observations."""

    def command(self, role):
        command, environment = super().command(role)
        environment["ARENA_METRICS"] = "1"
        return command, environment


def provenance(args):
    require(not base.git(base.ROOT, "status", "--porcelain"), "capacity_runner_source_dirty")
    return dict(
        tool_commit=base.git(base.ROOT, "rev-parse", "HEAD"),
        host=base.environment(),
        target=base.release_pins(args.service_root, args.release_manifest),
        release_manifest=artifact(args.release_manifest),
        fixture_sources=[artifact(base.ROOT / name) for name in (*base.SOURCES,
                           "tests/load/BusinessCapacityRun.py", "tools/load/BusinessCapacity.py",
                           "tools/load/BusinessCapacitySlo.py",
                           "tools/load/BusinessCapacityRecovery.py", "tools/load/BusinessCapacityRecoveryLoad.py")],
        storage_source=artifact(args.service_root / "services/storage/server.py"),
        clock_shim=artifact(args.clock_shim),
        pg_tools=[artifact(args.pg_bin / name) for name in ("postgres", "initdb", "pg_ctl", "psql")],
        pg_share=str(args.pg_share),
        pg_lib=str(args.pg_lib),
        dataset=base.DATASET,
    )


def seed_accounts(stack, work_dir, plateaus, reserve=0):
    """Allocate disjoint identities so an earlier rung cannot bind a later bot."""
    stack.seed_accounts(work_dir, 0, sum(plateau.cohorts for plateau in plateaus) + reserve)
    combined_path = work_dir / "measurement.json"
    accounts = read(combined_path)["accounts"]
    offset = 0
    for plateau in plateaus:
        size = 2 * plateau.cohorts
        stage_path = work_dir / f"{plateau.name}.accounts.json"
        write_json(stage_path, {"accounts": accounts[offset:offset + size]})
        offset += size
    require(offset + 2 * reserve == len(accounts), "capacity_account_count")
    return accounts[offset:]


def observe_stack(stack, stream):
    for role in ROLES:
        process = stack.children[role].process
        require(process is not None and process.poll() is None, "capacity_service_exit")
        observation = observe_service(role, process.pid, stack.ports[f"{role}-health"])
        stream.write(canonical(observation) + "\n")
    stream.flush()


def run_client(stack, output, credentials, plateau, spec, inflight, sample_ms):
    path = output / plateau.name
    command = [
        sys.executable, "-B", str(base.ROOT / "tools/load/BusinessCohortLoad.py"),
        "--port", str(stack.ports["gateway"]), "--accounts-file", str(credentials),
        "--report-dir", str(path), "--cohorts", str(plateau.cohorts),
        "--period-ms", str(plateau.period_ms), "--inflight", str(inflight),
        "--seed", str(spec.seed), "--input-events", str(spec.input_events),
        "--rate", str(spec.rate), "--cohort-timeout", str(spec.max_run_seconds), "--hdr",
    ]
    run_observed_client(stack, path, command, sample_ms, "summary.json")


def run_observed_client(stack, path, command, sample_ms, completion_file):
    tape = path.with_name(path.name + ".observations.jsonl")
    env = dict(os.environ, **stack.clock)
    with exclusive_text(tape) as metrics, exclusive_text(path.with_name(path.name + ".stdout")) as stdout, \
            exclusive_text(path.with_name(path.name + ".stderr")) as stderr:
        observe_stack(stack, metrics)
        with subprocess.Popen(command, cwd=base.ROOT, stdin=subprocess.DEVNULL,
                              stdout=stdout, stderr=stderr, env=env) as client:
            try:
                while client.poll() is None:
                    try:
                        client.wait(timeout=sample_ms / 1000)
                    except subprocess.TimeoutExpired:
                        observe_stack(stack, metrics)
                observe_stack(stack, metrics)
                require(client.returncode in (0, 1) and (path / completion_file).is_file(),
                        "capacity_load_client_failed")
            finally:
                if client.poll() is None:
                    client.terminate()
                    client.wait(timeout=10)
    tape.rename(path / "observations.jsonl")



def run_recovery(stack, args, output, work_dir, reserve, spec, pressure, safe):
    count = 2 * (pressure.cohorts + safe.cohorts)
    require(len(reserve) >= count, "capacity_recovery_account_count")
    output.mkdir(mode=0o700)
    profile = output / "profile.json"
    write_json(profile, dict(pressure=asdict(pressure), safe=asdict(safe), workload=asdict(spec)))
    credentials = work_dir / "recovery-accounts.json"
    write_json(credentials, {"accounts": reserve[:count]})
    path = output / "load"
    command = [
        sys.executable, "-B", str(base.ROOT / "tools/load/BusinessCapacityRecoveryLoad.py"),
        "--profile", str(profile), "--port", str(stack.ports["gateway"]), "--accounts-file", str(credentials),
        "--report-dir", str(path), "--inflight", str(args.inflight),
    ]
    run_observed_client(stack, path, command, args.sample_ms, "cutover.json")


def run(args):
    plan = read(args.plan)
    limits, spec, plateaus = validate_plan(plan)
    require(1 <= args.inflight <= MAX_INFLIGHT and
            0 < args.sample_ms * 1_000_000 < limits.max_observation_gap_ns, "capacity_sampling_profile")
    policy = Recovery(**plan["recovery"]) if "recovery" in plan else None
    if policy is not None:
        require(all(p.name != "recovery" for p in plateaus), "recovery_directory_conflict")
    reserve = 2 * max(p.cohorts for p in plateaus) if policy is not None else 0
    inputs = provenance(args)
    bound_plan = dict(plan, inflight=args.inflight, sample_period_ms=args.sample_ms, provenance=inputs)
    args.report_dir.mkdir(mode=0o700, parents=True)
    write_json(args.report_dir / "capacity-plan.json", dict(plan=bound_plan, sha256=fingerprint(bound_plan)))
    if args.prepare_only:
        return 0

    report = args.report_dir / "fixture.json"
    paths = inputs["target"]["binaries"]
    options = argparse.Namespace(
        repository_root=args.service_root, report=report, pg_bin=args.pg_bin,
        pg_share=args.pg_share, pg_lib=args.pg_lib,
        **{role: Path(paths[binary]["path"]) for role, binary in base.BINARIES.items()},
    )
    results = []
    recovery_steps = None
    with patch.object(subprocess.Popen, "kill", subprocess.Popen.terminate):
        stack = MetricsFixture(options, args.clock_shim)
        stack.cluster.close = stack.stop_database
        try:
            stack.setup()
            with tempfile.TemporaryDirectory(dir=stack.cluster.root, prefix="capacity-accounts-") as location:
                work_dir = Path(location)
                reserved_accounts = seed_accounts(stack, work_dir, plateaus, reserve)
                for plateau in plateaus:
                    require(base.environment() == inputs["host"], "capacity_host_profile_changed")
                    run_client(stack, args.report_dir, work_dir / f"{plateau.name}.accounts.json",
                               plateau, spec, args.inflight, args.sample_ms)
                    results.append(analyze_plateau(args.report_dir / plateau.name, plateau, limits, spec))
                    current = boundary(results)
                    print(json.dumps(dict(plateau=plateau.name, boundary=current["status"])), flush=True)
                    if current["status"] != "no_breach_observed":
                        break
                if policy is not None and current["status"] == "bracketed":
                    pressure = replace(plateau, name="pressure")
                    safe = safe_plateau(pressure, current["safe_ceiling_cohorts_per_second"])
                    run_recovery(stack, args, args.report_dir / "recovery", work_dir, reserved_accounts,
                                 spec, pressure, safe)
                    recovery_steps = pressure, safe
        finally:
            stack.close()
            write_json(report, stack.report)

    require(stack.report.get("cluster_cleaned") is True and len(stack.report.get("shutdowns", [])) == 6
            and stack.report.get("forced_kills") == 0 and not stack.report.get("cleanup_errors")
            and not stack.report.get("service_cleanup_errors"), "capacity_fixture_cleanup_failed")
    require(provenance(args) == inputs, "capacity_provenance_changed")
    result = summarize(args.report_dir)
    result["fixture"] = artifact(report)
    qualified = result["boundary"]["status"] == "bracketed"
    if recovery_steps:
        require(current == result["boundary"], "capacity_boundary_changed")
        by_name = {rung["name"]: rung for rung in result["rungs"]}
        recovery = analyze_recovery(args.report_dir / "recovery", policy, limits, spec, *recovery_steps,
                                    by_name[current["last_passing"]], by_name[current["first_breach"]],
                                    args.inflight, current["safe_ceiling_cohorts_per_second"])
        result["recovery"] = recovery
        qualified = recovery["status"] == "verified"
        if qualified:
            result["boundary"]["qualified_safe_cohorts_per_second"] = recovery["safe"][
                "measured_offered_cohorts_per_second"]
            result["pending_verification"] = ["limiting_resource_attribution"]
    write_json(args.report_dir / "capacity-report.json", result)
    return 0 if qualified else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "release-manifest", "service-root", "clock-shim", "pg-bin", "pg-share", "pg-lib"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--inflight", type=int, required=True)
    parser.add_argument("--sample-ms", type=int, default=2000)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    try:
        for name in ("plan", "release_manifest", "service_root", "clock_shim", "pg_bin", "pg_share", "pg_lib"):
            setattr(args, name, getattr(args, name).resolve(strict=True))
        args.report_dir = args.report_dir.resolve()
        return run(args)
    except (HTTPException, ImportError, KeyError, LoadError, OSError, ValueError, TypeError,
            subprocess.SubprocessError) as error:
        print(f"capacity runner: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

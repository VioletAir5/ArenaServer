import argparse
import itertools
import json
import math
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1].parent / "day46-business-baseline"
BASELINE_SCRIPT = ROOT / "tests/load/BusinessBaselineRun.py"
sys.dont_write_bytecode = True
sys.path.insert(0, str(BASELINE_SCRIPT.parent))
import BusinessBaselineRun as run

ARMS = ("control", "candidate")
GATEWAY = "services/gateway/app/ArenaServer"

def accepted_manifests():
    manifests = {arm: run.read(HERE / f"prepare-{arm}/manifest.json") for arm in ARMS}
    profiles = {arm: manifest["profile"] for arm, manifest in manifests.items()}
    for arm, manifest in manifests.items():
        assert manifest["version"] == 1 and manifest["trial_count"] == run.TRIAL_COUNT
        assert manifest["profile_sha256"] == run.fingerprint(profiles[arm])
        assert run.profile(manifest["options"]) == profiles[arm]
    control, candidate = (profiles[arm] for arm in ARMS)
    assert {key for key in control if control[key] != candidate[key]} == {"target"}
    ct, vt = control["target"], candidate["target"]
    assert {key for key in ct if ct[key] != vt[key]} == {"server_commit", "binaries"}
    assert {key for key in ct["binaries"] if ct["binaries"][key] != vt["binaries"][key]} == {GATEWAY}
    return manifests

def select_pairs():
    for index in range(1, run.TRIAL_COUNT + 1):
        yield index, ARMS if index % 2 else ARMS[::-1]

def ensure_day45_finished(ledger):
    job = run.read(ledger)["day45_sustained_backlog_correlation"]["execution"]
    for item in job["state"].get("processes", {}).values():
        stat = Path(f"/proc/{item['pid']}/stat")
        try:
            fields = stat.read_text().rsplit(") ", 1)[1].split()
        except FileNotFoundError:
            continue
        if fields[0] != "Z" and int(fields[19]) == item["start_ticks"]:
            raise RuntimeError(f"Day 45 original process {item['pid']} is still running")
    for arm in ("default", "profiled"):
        result = Path(job["source"]["path"]).parent / f"ab-{arm}" / "verification.json"
        if not result.is_file():
            raise RuntimeError(f"Day 45 {arm} has no terminal verification artifact")

def metrics(trial):
    result = {"completed_cohorts_per_sec": trial["completed_cohorts_per_second"]}
    for name, latency in trial["scenario_latency_ns"].items():
        result[f"{name}_p99_ns"] = latency["p99"]
    by_role = trial["service_cpu_and_rss"]["measurement"]
    for name, resource in by_role.items():
        result[f"{name}_cpu_cores"] = resource["cpu_fraction_of_one_core"]
        result[f"{name}_peak_rss_bytes"] = resource["peak_rss_bytes"]
    return result

def compare(control, candidate):
    records = [report["trials"] for report in (control, candidate)]
    assert all(len(rows) == run.TRIAL_COUNT for rows in records)
    for left, right in zip(*records):
        assert left["trial"] == right["trial"] and left["phase_plan_sha256"] == right["phase_plan_sha256"]
    measurements = [[metrics(t) for t in rows] for rows in records]
    result = {}
    for key in sorted(measurements[0][0]):
        ctl, var = ([item[key] for item in arm] for arm in measurements)
        if any(value is None or not math.isfinite(value) or value <= 0 for value in (*ctl, *var)):
            result[key] = dict(status="unavailable", control=ctl, candidate=var)
            continue
        direction = 1 if key.endswith("_per_sec") else -1
        improvements = [direction * ((b / a) - 1) for a, b in zip(ctl, var)]
        resamples = sorted(statistics.median(sample) for sample in
                           itertools.product(improvements, repeat=len(improvements)))
        lower, upper = (resamples[round((len(resamples) - 1) * p)] for p in (0.025, 0.975))
        cv = [statistics.stdev(values) / statistics.mean(values) for values in (ctl, var)]
        result[key] = dict(control=ctl, candidate=var, cv=cv,
                           paired_median_improvement=statistics.median(improvements),
                           paired_percentile_bootstrap_ci95=[lower, upper],
                           exceeds_twice_noise=(statistics.median(improvements) > 2 * max(cv)
                                               and lower > 0),
                           observed_median_regression_gt_5_percent=statistics.median(improvements) < -0.05)
    essential = [key for key in result if key.endswith("_p99_ns") or key.endswith("_per_sec")]
    return dict(
        metrics=result,
        hard_guard_observed_regressions=[key for key in essential
                                         if result[key].get("observed_median_regression_gt_5_percent")],
        hard_guard_missing=[key for key in essential if result[key].get("status") == "unavailable"],
        request_outcomes={arm: report["raw_outcomes"] for arm, report in zip(ARMS, (control, candidate))},
        allocation_per_op_coverage="E2E not measured by this workload; consult isolated allocation evidence separately.",
        automatic_selection=False,
    )

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--day45-ledger", type=Path, default=HERE.parents[3] / "64day-progress.json")
    args = parser.parse_args()
    manifests = accepted_manifests()
    order = [{"trial": index, "arms": list(arms)} for index, arms in select_pairs()]
    if args.verify_only:
        print(json.dumps({"matched": True, "pair_order": order}))
        return
    require_output = args.output.resolve(strict=False) if args.output else None
    if require_output is None:
        parser.error("--output is required for a live run")
    ensure_day45_finished(args.day45_ledger)
    require_output.mkdir(mode=0o700, parents=True)
    perf = shutil.which("perf")
    with (require_output / "perf-probe.log").open("x") as log:
        available = bool(perf and subprocess.run([perf, *run.PERF_ARGS, "--", "/bin/true"],
                                                 stdout=log, stderr=log).returncode == 0)
    run.write_json(require_output / "order.json", order)
    for arm, manifest in manifests.items():
        directory = require_output / arm
        directory.mkdir(mode=0o700)
        run.write_json(directory / "manifest.json", manifest)
    with patch.object(subprocess.Popen, "kill", subprocess.Popen.terminate):
        for index, ordered_arms in select_pairs():
            for arm in ordered_arms:
                manifest = manifests[arm]
                assert run.environment() == manifest["profile"]["host"]
                run.trial(manifest["options"], manifest["profile"], require_output / arm, index, perf, available)
                print(json.dumps({"trial": index, "completed_arm": arm}), flush=True)
    assert accepted_manifests() == manifests
    reports = [run.summarize(require_output / arm, require_output / arm / "analysis") for arm in ARMS]
    run.write_json(require_output / "comparison.json", compare(*reports))

if __name__ == "__main__":
    main()

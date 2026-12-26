"""Resume complete A/B pairs in a fresh directory while preserving all earlier artifacts."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from unittest.mock import patch

import GatewayOwnershipAB as ab
from BusinessBaseline import artifact, summarize_trial


def prefix(original, manifests, order):
    ab.run.require(ab.run.read(original / "order.json") == order, "original_pair_order_changed")
    for arm, manifest in manifests.items():
        ab.run.require(ab.run.read(original / arm / "manifest.json") == manifest, "original_manifest_changed")
    reused = []
    with tempfile.TemporaryDirectory(prefix="arena-reused-pairs-") as folder:
        scratch = Path(folder)
        for idx in range(1, ab.run.TRIAL_COUNT + 1):
            if not all((original / arm / f"trial-{idx}" / "trial.json").is_file() for arm in ab.ARMS):
                break
            evidence = {}
            for arm, manifest in manifests.items():
                directory = scratch / f"{arm}-{idx}"
                directory.mkdir()
                trial = summarize_trial(original / arm, idx, manifest, directory)
                evidence[arm] = {
                    "trial": trial["source"],
                    "successful_cohorts": trial["successful_cohorts"],
                    "physical_requests": trial["raw"]["total_requests"],
                }
            reused.append(evidence)
    return reused


def ensure_original_stopped(ledger):
    details = ab.run.read(ledger)["day48_gateway_request_ownership"]["ab_preparation"]["live"]
    proc = details["process"]
    stat = Path(f"/proc/{proc['pid']}/stat")
    if stat.exists():
        raw = stat.read_text().rsplit(") ", 1)[1].split()
        ab.run.require(raw[0] == "Z" or int(raw[19]) != proc["start_ticks"], "previous_ab_still_active")
    return Path(details["output_dir"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--ledger", type=Path, default=ab.HERE.parents[3] / "64day-progress.json")
    args = parser.parse_args()
    original = ensure_original_stopped(args.ledger)
    ab.ensure_day45_finished(args.ledger)
    manifests = ab.accepted_manifests()
    order = [{"trial": idx, "arms": list(arms)} for idx, arms in ab.select_pairs()]
    reused = prefix(original, manifests, order)
    evidence = dict(
        completed_old_pairs=reused,
        source_order=artifact(original / "order.json"),
        new_boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        retained_original_path=str(original),
        boot_caveat="The previous WSL boot ended before pair 2. Whole pairs remain within their own boot.",
    )
    if args.verify_only:
        print(json.dumps(evidence))
        return
    if args.output is None:
        parser.error("--output is required for a live continuation")
    output = args.output.resolve()
    output.mkdir(mode=0o700, parents=True)
    ab.run.write_json(output / "resumption.json", evidence)
    ab.run.write_json(output / "order.json", order)
    for arm, manifest in manifests.items():
        target = output / arm
        target.mkdir(mode=0o700)
        ab.run.write_json(target / "manifest.json", manifest)
        for idx in range(1, len(reused) + 1):
            (target / f"trial-{idx}").symlink_to(original / arm / f"trial-{idx}", target_is_directory=True)
    perf = shutil.which("perf")
    with (output / "perf-probe.log").open("x") as log:
        available = bool(perf and subprocess.run([perf, *ab.run.PERF_ARGS, "--", "/bin/true"],
                                                  stdout=log, stderr=log).returncode == 0)
    with patch.object(subprocess.Popen, "kill", subprocess.Popen.terminate):
        for idx, ordered_arms in ab.select_pairs():
            if idx <= len(reused):
                continue
            for arm in ordered_arms:
                manifest = manifests[arm]
                ab.run.require(ab.run.environment() == manifest["profile"]["host"], "host_profile_changed")
                ab.run.trial(manifest["options"], manifest["profile"], output / arm, idx, perf, available)
                print(json.dumps({"trial": idx, "completed_arm": arm}), flush=True)
    ab.run.require(ab.accepted_manifests() == manifests, "profile_changed_during_run")
    reports = [ab.run.summarize(output / arm, output / arm / "analysis") for arm in ab.ARMS]
    result = ab.compare(*reports)
    result["resumption"] = evidence
    ab.run.write_json(output / "comparison.json", result)


if __name__ == "__main__":
    main()

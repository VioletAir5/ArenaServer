#!/usr/bin/env python3
"""Run paired codec microbenchmarks. The results cannot select an end-to-end winner."""
import argparse
from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys

VARIANTS = ("heap-copy", "heap-move", "arena-copy", "batch-8")
REPETITIONS = 5
FRAMES_PER_ROUND = 8
ALLOCATION_SUMMARY = re.compile(r"total heap usage:\s+([\d,]+) allocs,")


def checksum(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def invoke(command, path, frames):
    with path.open("x", encoding="utf-8") as output, path.with_suffix(
            ".stderr").open("x", encoding="utf-8") as errors:
        subprocess.run(command, env=dict(os.environ, LC_ALL="C"), stdout=output,
                       stderr=errors, check=True, timeout=90)
    value = json.loads(path.read_text())
    if value["frames_checked"] != frames or value["elapsed_ns"] <= 0:
        raise ValueError("unexpected measured frame count or time")
    return value


def allocation_count(valgrind, binary, variant, rounds, path, setup_only):
    log = path.with_suffix(".memcheck.log")
    command = [valgrind, "--tool=memcheck", "--leak-check=no", "--error-exitcode=97",
               f"--log-file={log}", str(binary), variant, str(rounds)]
    if setup_only:
        command.append("--setup-only")
    sample = invoke(command, path, 0 if setup_only else FRAMES_PER_ROUND * rounds)
    text = log.read_text()
    counts = ALLOCATION_SUMMARY.findall(text)
    if len(counts) != 1 or "ERROR SUMMARY: 0 errors" not in text:
        raise ValueError("allocation run has invalid Memcheck evidence")
    return int(counts[0].replace(",", "")), sample, command


def statistics_for(values):
    if len(values) != REPETITIONS or not all(math.isfinite(x) and x >= 0 for x in values):
        raise ValueError("need five finite codec observations")
    mean = statistics.fmean(values)
    sd = statistics.stdev(values)
    # Two-sided t interval for five observations (four degrees of freedom).
    radius = 2.776445 * sd / math.sqrt(REPETITIONS)
    return dict(values=values, mean=mean, sample_sd=sd,
                sample_cv_percent=100 * sd / mean if mean else None,
                mean_ci95=[mean - radius, mean + radius])


def run(args):
    binary, output = args.binary.resolve(strict=True), args.report_dir.resolve()
    valgrind = shutil.which("valgrind")
    if not valgrind:
        raise ValueError("Valgrind is required for independent allocation counts")
    if not 1 <= args.rounds <= 1_000_000 or not 1 <= args.allocation_rounds <= 10_000:
        raise ValueError("rounds outside bounds")
    initial_affinity = os.sched_getaffinity(0)
    if args.core not in initial_affinity:
        raise ValueError("core not in the current CPU affinity")
    # Descendants inherit this pinned affinity across both timing and allocation runs.
    os.sched_setaffinity(0, {args.core})
    try:
        output.mkdir(mode=0o700, parents=True, exist_ok=False)
        sha = checksum(binary)
        raw = defaultdict(list)
        orders = []
        expected_frame_bytes = None
        n_frames = args.rounds * FRAMES_PER_ROUND
        for repetition in range(REPETITIONS):
            shift = repetition % len(VARIANTS)
            order = VARIANTS[shift:] + VARIANTS[:shift]
            orders.append(order)
            for variant in order:
                directory = output / f"trial-{repetition+1}" / variant
                directory.mkdir(parents=True, mode=0o700)
                command = [str(binary), variant, str(args.rounds)]
                sample = invoke(command, directory / "timing.json", n_frames)
                corpus_bytes = sample["wire_bytes_per_corpus"]
                if expected_frame_bytes is None:
                    expected_frame_bytes = corpus_bytes
                if sample["variant"] != variant or not corpus_bytes or corpus_bytes != expected_frame_bytes:
                    raise ValueError("inconsistent timing corpus")
                raw[variant].append(dict(
                    sample=sample,
                    frames_per_second=n_frames * 1_000_000_000 / sample["elapsed_ns"],
                    commands=[command]))
        # Finish uninstrumented timings before starting the separate,
        # slower allocation passes.
        for variant, records in raw.items():
            for trial, record in enumerate(records, 1):
                directory = output / f"trial-{trial}" / variant
                control, control_sample, control_cmd = allocation_count(
                    valgrind, binary, variant, args.allocation_rounds, directory / "setup.json", True)
                allocated, alloc_sample, alloc_cmd = allocation_count(
                    valgrind, binary, variant, args.allocation_rounds, directory / "allocations.json", False)
                if allocated < control or any(
                    sample["variant"] != variant or sample["wire_bytes_per_corpus"] != expected_frame_bytes
                    for sample in (control_sample, alloc_sample)
                ):
                    raise ValueError("inconsistent allocation controls")
                record.update(alloc_per_op=(allocated-control) / alloc_sample["frames_checked"],
                              process_allocations=allocated, setup_allocations=control)
                record["commands"].extend((control_cmd, alloc_cmd))
        if checksum(binary) != sha:
            raise ValueError("codec binary changed during the matrix")
        metrics = {}
        for variant, records in raw.items():
            metrics[variant] = {}
            for key in ("p50_ns", "p95_ns", "p99_ns", "cpu_us", "peak_rss_bytes"):
                metrics[variant][key] = statistics_for([r["sample"][key] for r in records])
            for key in ("frames_per_second", "alloc_per_op"):
                metrics[variant][key] = statistics_for([r[key] for r in records])
        baseline = metrics[VARIANTS[0]]["frames_per_second"]
        comparisons = {}
        for name in VARIANTS[1:]:
            candidate = metrics[name]["frames_per_second"]
            gain = (candidate["mean"] / baseline["mean"] - 1) * 100
            noise = max(candidate["sample_cv_percent"], baseline["sample_cv_percent"])
            comparisons[name] = dict(codec_throughput_gain_percent=gain,
                two_times_larger_throughput_cv_percent=2 * noise, above_codec_noise=gain > 2 * noise)
        report = dict(binary=str(binary), binary_sha256=sha, affinity_cpu=args.core,
                      corpus_bytes_per_round=expected_frame_bytes, iteration_order=orders,
                      measured_rounds=args.rounds, allocation_rounds=args.allocation_rounds,
                      repeats=REPETITIONS, raw=dict(raw), metrics=metrics, comparisons=comparisons,
                      baseline=VARIANTS[0], deployment_selected=None,
                      scope="Single-owner codec microbenchmark. Timing runs are separate from Memcheck counts.")
        with (output / "matrix.json").open("x", encoding="utf-8") as result:
            json.dump(report, result, indent=2, allow_nan=False)
            result.write("\n")
        print(str(output / "matrix.json"))
    finally:
        os.sched_setaffinity(0, initial_affinity)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--core", type=int, required=True)
    parser.add_argument("--rounds", type=int, default=100_000)
    parser.add_argument("--allocation-rounds", type=int, default=1_000)
    args = parser.parse_args()
    try:
        run(args)
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        print(f"codec matrix error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Repeat the pure model and manual-clock policy suites in shuffled order."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time


SUITES = {
    "lifecycle": "tests/domain/arena_domain_tests",
    "queue_recovery": "tests/match/arena_match_recovery_tests",
    "room_runtime": "tests/room/arena_room_runtime_tests",
    "match_and_presence": "tests/domain/arena_domain_policy_tests",
}


def run_suite(binary, log, repetitions, seed):
    command = [
        str(binary), "--gtest_color=no", "--gtest_shuffle",
        f"--gtest_repeat={repetitions}", f"--gtest_random_seed={seed}",
    ]
    fingerprint = hashlib.sha256(binary.read_bytes()).hexdigest()
    started = time.monotonic()
    with log.open("x", encoding="utf-8") as output:
        try:
            completed = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, timeout=600)
            status = completed.returncode
        except subprocess.TimeoutExpired:
            status = "timeout"
        except OSError as error:
            output.write(f"Could not start test binary: {error}\n")
            status = "spawn_error"
    text = log.read_text(encoding="utf-8", errors="replace")
    seeds = list(map(int, re.findall(r"Randomizing tests' orders with a seed of (\d+)", text)))
    passed = list(map(int, re.findall(r"^\[\s+PASSED\s+\] (\d+) tests?\.$", text, re.MULTILINE)))
    started_counts = list(map(int, re.findall(r"^\[==========\] Running (\d+) tests? from ", text, re.MULTILINE)))
    stable = hashlib.sha256(binary.read_bytes()).hexdigest() == fingerprint
    ok = status == 0 and len(set(seeds)) == len(seeds) == repetitions and stable
    ok = ok and len(passed) == repetitions and min(passed) > 0 and len(set(passed)) == 1
    ok = ok and passed == started_counts
    return {
        "passed": ok, "exit_status": status, "binary": str(binary), "binary_sha256": fingerprint,
        "initial_seed": seed, "observed_seeds": seeds, "successful_test_invocations": sum(passed),
        "elapsed_seconds": time.monotonic() - started, "log": str(log),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, default=100)
    parser.add_argument("--seed", type=int, default=4039)
    args = parser.parse_args()
    if not 1 <= args.repetitions <= 100 or not 1 <= args.seed <= 99999:
        parser.error("expected 1 to 100 repetitions and a seed between 1 and 99999")

    build = args.build_dir.resolve()
    binaries = {suite: build / path for suite, path in SUITES.items()}
    if missing := [str(binary) for binary in binaries.values() if not binary.is_file()]:
        parser.error("build arena_deterministic_domain_tests first. Missing " + ", ".join(missing))
    output = args.output_dir.resolve()
    output.mkdir(mode=0o700, parents=True)
    results = {
        suite: run_suite(binary, output / f"{suite}.log", args.repetitions, args.seed)
        for suite, binary in binaries.items()
    }
    accepted = all(result["passed"] for result in results.values())
    report = output / "deterministic-domain.json"
    report.write_text(json.dumps({
        "passed": accepted, "repetitions": args.repetitions, "suites": results,
    }, indent=2) + "\n", encoding="utf-8")
    print(report)
    return 0 if accepted else 1


if __name__ == "__main__":
    sys.exit(main())

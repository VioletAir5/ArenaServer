#!/usr/bin/env python3
"""Run five fresh private business baselines with five minutes of real warmup each."""
import argparse
import csv
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT / "tests/lobby", ROOT / "tools/load"):
    sys.path.insert(0, str(folder))

from BusinessBaseline import (TRIAL_COUNT, WARMUP_NS, artifact, fingerprint, read, summarize, write_json)
from BusinessCohortLoad import MAX_COHORTS, MAX_INFLIGHT
from BusinessLoad import Spec, exclusive_text, require, LoadError
from ServiceStackFixture import ServiceStack

BINARIES = {
    "auth": "services/auth/ArenaAuth",
    "lobby": "services/lobby/ArenaLobby",
    "gateway": "services/gateway/app/ArenaServer",
    "room": "services/room/worker/ArenaRoom",
    "descriptor": "shared/generated/rpc.desc",
}
SOURCES = (
    "tests/load/BusinessBaselineRun.py", "tools/load/BusinessBaseline.py", "tools/load/BusinessLoad.py",
    "tools/load/BusinessCohortLoad.py", "tools/load/BusinessProtocol.py", "tools/load/requirements-hdr.txt",
    "tests/lobby/ServiceStackFixture.py", "tests/auth/AuthProcessIntegrationTest.py",
    "tests/storage/StorageMigrationTest.py", "services/storage/fixtures/seed.sql",
)
PERF_ARGS = ("stat", "-x,", "-e", "task-clock:u")
DATASET = dict(first_account_id=50001, first_player_id=70001,
               first_mmr=100, mmr_bands=16, mmr_step=600, battle_ticks=120)


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def optional_text(path):
    try:
        return Path(path).read_text().strip()
    except FileNotFoundError:
        return None


def environment():
    cpus = sorted(os.sched_getaffinity(0))
    cpu_models = set()
    for line in Path("/proc/cpuinfo").read_text().splitlines():
        name, _, value = line.partition(":")
        if name.strip() in ("model name", "Hardware"):
            cpu_models.add(value.strip())
    memtotal = next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines()
                    if line.startswith("MemTotal:"))
    return dict(kernel=platform.release(), architecture=platform.machine(), affinity=cpus,
                cpu_models=sorted(cpu_models), memory_total_bytes=int(memtotal) * 1024,
                cpu_quota=optional_text("/sys/fs/cgroup/cpu.max"),
                cgroup_memory_limit=optional_text("/sys/fs/cgroup/memory.max"),
                governors={str(cpu): optional_text(
                    f"/sys/devices/system/cpu/cpu{cpu}/cpufreq/scaling_governor") for cpu in cpus})


def release_pins(service_root, release_manifest):
    import hdrh.histogram
    import psycopg

    manifest = read(release_manifest)
    build = Path(manifest["view"]).resolve()
    require(git(service_root, "rev-parse", "HEAD") == manifest["source_commit"]
            and not git(service_root, "status", "--porcelain"), "service_source_identity")
    paths = {}
    for name in BINARIES.values():
        pinned = artifact(build / name)
        require(manifest["ELFs"][name] == pinned["sha256"], "release_binary_hash")
        paths[name] = pinned
    cache = build / "CMakeCache.txt"
    config = {}
    for line in cache.read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep and any(key.startswith(prefix) for prefix in (
            "CMAKE_CXX_COMPILER:", "CMAKE_BUILD_TYPE:", "CMAKE_CXX_FLAGS",
            "CMAKE_C_COMPILER:", "CMAKE_C_FLAGS", "CMAKE_EXE_LINKER_FLAGS",
        )):
            config[key.split(":")[0]] = value
    require(config["CMAKE_BUILD_TYPE"] == "Release", "not_release_build")
    compiler = Path(config["CMAKE_CXX_COMPILER"])
    recipe = [artifact(cache), artifact(build / "build.ninja"), artifact(build / "CMakeFiles/rules.ninja")]
    return dict(server_commit=manifest["source_commit"], binaries=paths, build_recipe=recipe,
                compile_config=config, compiler_banner=subprocess.check_output(
                    [str(compiler), "--version"], text=True).splitlines()[0],
                python=sys.version, python_driver=artifact(Path(psycopg.__file__)),
                hdr_dependency=artifact(Path(hdrh.histogram.__file__)))


def workload(options):
    period = options["period_ms"]
    require(10 <= period <= 60000 and 1 <= options["inflight"] <= MAX_INFLIGHT, "baseline_rate_bound")
    warmup = (WARMUP_NS // 1_000_000 + period - 1) // period
    measurement = options["measure_cohorts"]
    require(1 <= measurement <= MAX_COHORTS and warmup <= MAX_COHORTS, "baseline_cohort_bound")
    args = dict(input_events=options["input_events"], rate=options["input_rate"],
                max_run_seconds=options["cohort_timeout"])
    warmup_spec = vars(Spec(seed=options["seed"] ^ 0xD245D245, **args))
    measurement_spec = vars(Spec(seed=options["seed"], **args))
    return dict(period_ms=period, max_inflight=options["inflight"],
                warmup_cohorts=warmup, measurement_cohorts=measurement,
                warmup=warmup_spec, measurement=measurement_spec)


def profile(options):
    require(not git(ROOT, "status", "--porcelain"), "benchmark_source_dirty")
    return dict(tool_commit=git(ROOT, "rev-parse", "HEAD"), host=environment(),
                target=release_pins(Path(options["service_root"]), Path(options["release_manifest"])),
                fixture_recipe=[artifact(ROOT / name) for name in SOURCES],
                dependencies=[artifact(Path(options["clock_shim"])), *(
                    artifact(Path(options["pg_bin"]) / name)
                    for name in ("postgres", "initdb", "pg_ctl", "psql"))],
                dataset=DATASET, workload=workload(options), perf_args=list(PERF_ARGS))


class Fixture(ServiceStack):
    def __init__(self, args, clock_shim):
        super().__init__(args, battle_ticks=DATASET["battle_ticks"])
        monotonic_before = time.monotonic_ns()
        civil = time.time_ns()
        origin = (monotonic_before + time.monotonic_ns()) // 2
        self.clock = {"LD_PRELOAD": str(clock_shim), "ARENA_TEST_CLOCK_REALTIME_NS": str(civil),
                      "ARENA_TEST_CLOCK_MONOTONIC_NS": str(origin)}
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.mux_port = listener.getsockname()[1]
        require(self.mux_port not in self.ports.values(), "private_port_collision")

    def command(self, role):
        command, env = super().command(role)
        env.update(self.clock)
        if role in ("gateway", "lobby"):
            env.update(ARENA_LOBBY_INPUT_MUX_PORT=str(self.mux_port), ARENA_LOBBY_INPUT_MUX_WINDOW="16")
        return command, env

    def stop_database(self):
        if (self.cluster.data / "postmaster.pid").exists():
            self.cluster.stop_server()
        self.cluster.tmp.cleanup()

    def seed_accounts(self, credentials, warmup, measured):
        self.query("""
            INSERT INTO arena.account(account_id, account_name, password_digest)
            SELECT %s - 1 + n, 'baseline-bot-' || n, password_digest
            FROM generate_series(1, %s) AS n
            CROSS JOIN (SELECT password_digest FROM arena.account WHERE account_name = 'alice') AS seed
        """, (DATASET["first_account_id"], 2 * (warmup + measured)))
        self.query("""
            INSERT INTO arena.player(player_id, account_id, display_name, mmr)
            SELECT %s - 1 + n, %s - 1 + n, 'Baseline Bot ' || n,
                   %s + (((n - 1) / 2) %% %s) * %s
            FROM generate_series(1, %s) AS n
        """, (DATASET["first_player_id"], DATASET["first_account_id"], DATASET["first_mmr"],
              DATASET["mmr_bands"], DATASET["mmr_step"], 2 * (warmup + measured)))
        for stage, begin, end in (("warmup", 1, 2 * warmup + 1),
                                  ("measurement", 2 * warmup + 1, 2 * (warmup + measured) + 1)):
            write_json(credentials / f"{stage}.json", {"accounts": [
                dict(account=f"baseline-bot-{index}", password=self.password)
                for index in range(begin, end)]})


def resource_sample(stack, stage, output, client_pid=None):
    observed = time.monotonic_ns()
    page = os.sysconf("SC_PAGE_SIZE")
    hertz = os.sysconf("SC_CLK_TCK")
    processes = {name: child.process.pid for name, child in stack.children.items()}
    if client_pid is not None:
        processes["perf_or_client_launcher"] = client_pid
    for role, pid in processes.items():
        try:
            stats = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
        except FileNotFoundError:
            if role == "perf_or_client_launcher":
                continue
            raise
        output.writerow((stage, observed, role, pid, int(stats[19]),
                         (int(stats[11]) + int(stats[12])) * 1_000_000_000 // hertz, int(stats[21]) * page))


def invoke_client(stack, stage, directory, accounts, options, resources, perf, perf_collected):
    spec = options[stage]
    command = [
        sys.executable, "-B", str(ROOT / "tools/load/BusinessCohortLoad.py"), "--port", str(stack.ports["gateway"]),
        "--accounts-file", str(accounts), "--report-dir", str(directory / stage), "--seed", str(spec["seed"]),
        "--cohorts", str(options[f"{stage}_cohorts"]), "--period-ms", str(options["period_ms"]),
        "--inflight", str(options["max_inflight"]), "--input-events", str(spec["input_events"]),
        "--rate", str(spec["rate"]), "--cohort-timeout", str(spec["max_run_seconds"]), "--hdr",
    ]
    report = directory / "measurement.perf.csv"
    if stage == "measurement" and perf_collected:
        command = [perf, *PERF_ARGS, "-o", str(report), "--", *command]
    elif stage == "measurement":
        with exclusive_text(report) as stream:
            stream.write("# perf stat task-clock unavailable; see perf-probe.log\n")
    env = dict(os.environ, **stack.clock)
    with exclusive_text(directory / f"{stage}.stdout") as stdout, \
            exclusive_text(directory / f"{stage}.stderr") as stderr:
        with subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                              env=env) as client:
            while client.poll() is None:
                resource_sample(stack, stage, resources, client.pid)
                try:
                    client.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    continue
            require(client.returncode in (0, 1) and (directory / stage / "summary.json").is_file(),
                    f"{stage}_process_or_artifact_failure")
            return client.returncode


def trial(options, config, output, index, perf, perf_collected):
    directory = output / f"trial-{index}"
    directory.mkdir(mode=0o700)
    paths = config["target"]["binaries"]
    stack = Fixture(argparse.Namespace(repository_root=ROOT, report=directory / "fixture.json",
        **{key: Path(paths[name]["path"]) for key, name in BINARIES.items()},
        **{key: Path(options[key]) for key in ("pg_bin", "pg_share", "pg_lib")}), Path(options["clock_shim"]))
    stack.cluster.close = stack.stop_database
    exit_codes = {}
    try:
        stack.setup()
        with tempfile.TemporaryDirectory(dir=stack.cluster.root, prefix="baseline-accounts-") as location, \
                exclusive_text(directory / "service-resources.csv") as stream:
            resources = csv.writer(stream, lineterminator="\n")
            resources.writerow(("stage", "monotonic_ns", "role", "pid", "start_ticks", "cpu_time_ns", "rss_bytes"))
            work = config["workload"]
            credentials = Path(location)
            stack.seed_accounts(credentials, work["warmup_cohorts"], work["measurement_cohorts"])
            resource_sample(stack, "idle", resources)
            time.sleep(1)
            resource_sample(stack, "idle", resources)
            for stage in ("warmup", "measurement"):
                exit_codes[stage] = invoke_client(stack, stage, directory, credentials / f"{stage}.json",
                                                   work, resources, perf, perf_collected)
    finally:
        stack.close()
        write_json(directory / "fixture.json", stack.report)
        write_json(directory / "trial.json", dict(trial=index, profile_sha256=fingerprint(config),
            client_status=exit_codes, environment_matched=environment() == config["host"],
            six_services_exited_gracefully=stack.report.get("cluster_cleaned") is True and
                len(stack.report.get("shutdowns", [])) == 6 and stack.report.get("forced_kills") == 0
                and not stack.report.get("cleanup_errors") and not stack.report.get("service_cleanup_errors"),
            perf_collected=perf_collected))


def run(options, output, expected=None, prepare_only=False):
    config = profile(options)
    require(expected is None or config == expected, "replay_profile_changed")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    manifest_path = output / "manifest.json"
    imports = os.pathsep.join(str(Path(config["target"][key]["path"]).parents[1])
                              for key in ("python_driver", "hdr_dependency"))
    manifest = dict(version=1, trial_count=TRIAL_COUNT, profile=config, profile_sha256=fingerprint(config),
                    options=options, replay_command=["env", f"PYTHONPATH={imports}", sys.executable, "-B",
                        str(Path(__file__).resolve()), "--replay", str(manifest_path),
                        "--report-dir", "NEW_REPORT_DIRECTORY"])
    write_json(manifest_path, manifest)
    perf = shutil.which("perf")
    perf_collected = False
    with exclusive_text(output / "perf-probe.log") as stream:
        if perf:
            perf_collected = subprocess.run([perf, *PERF_ARGS, "--", "/bin/true"], stdout=stream,
                                            stderr=stream, check=False).returncode == 0
        else:
            stream.write("perf executable not found\n")
    if prepare_only:
        print(json.dumps(dict(manifest=str(manifest_path), perf_available=perf_collected)))
        return 0
    # The private fixture uses SIGTERM for normal teardown, including its fallback.
    with patch.object(subprocess.Popen, "kill", subprocess.Popen.terminate):
        for index in range(1, TRIAL_COUNT + 1):
            require(environment() == config["host"], "host_profile_changed_before_trial")
            trial(options, config, output, index, perf, perf_collected)
            print(json.dumps(dict(completed_trial=index, total=TRIAL_COUNT)), flush=True)
    require(profile(options) == config, "profile_changed_during_baseline")
    result = summarize(output, output / "analysis")
    return int(result["needs_variance_explanation"]
               or result["valid_perf_trial_count"] != TRIAL_COUNT
               or result["valid_warmup_trial_count"] != TRIAL_COUNT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("release-manifest", "service-root", "clock-shim", "pg-bin", "pg-share", "pg-lib"):
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--prepare-only", action="store_true",
                        help="verify inputs and write the manifest without starting private services")
    parser.add_argument("--seed", type=int, default=1927)
    parser.add_argument("--measure-cohorts", type=int, default=48)
    parser.add_argument("--period-ms", type=int, default=2000)
    parser.add_argument("--inflight", type=int, default=16)
    parser.add_argument("--input-events", type=int, default=8)
    parser.add_argument("--input-rate", type=int, default=3)
    parser.add_argument("--cohort-timeout", type=int, default=30)
    args = parser.parse_args()
    try:
        if args.replay:
            saved = read(args.replay)
            require(saved["version"] == 1 and saved["trial_count"] == TRIAL_COUNT
                    and saved["profile_sha256"] == fingerprint(saved["profile"]), "replay_manifest_identity")
            return run(saved["options"], args.report_dir.resolve(), saved["profile"], args.prepare_only)
        options = vars(args).copy()
        del options["replay"], options["report_dir"], options["prepare_only"]
        for name in ("release_manifest", "service_root", "clock_shim", "pg_bin", "pg_share", "pg_lib"):
            require(options[name] is not None, f"missing_{name}")
            options[name] = str(options[name].resolve(strict=True))
        return run(options, args.report_dir.resolve(), prepare_only=args.prepare_only)
    except (KeyError, OSError, ValueError, ImportError, LoadError, subprocess.SubprocessError) as error:
        print(f"baseline runner error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

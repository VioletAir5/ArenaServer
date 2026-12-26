#!/usr/bin/env python3
"""Reviewable serial supervisor validation; synthetic executable fixtures only.

No real service acceptance, native build, database, remote write, or clock change.
Requires --execute; source hashes and HEAD must match source-freeze.json.
"""
import argparse
from datetime import datetime, timezone
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
import hashlib

sys.dont_write_bytecode = True
CACHE = Path(__file__).resolve().parent
MANIFEST = CACHE / "source-freeze.json"
RUN_DIR = None
MAX_FILE = 1024 * 1024
MAX_CASE = 8 * MAX_FILE


def write_json(path, value, *, exclusive=False):
    with path.open("x" if exclusive else "w") as stream:
        stream.write(json.dumps(value, indent=2, allow_nan=False) + "\n")


def latest_report(stage):
    index = CACHE / (stage + "-latest-index.json")
    if not index.exists():
        return None
    path = (CACHE / json.loads(index.read_text())["report"]).resolve()
    if CACHE / "runs" not in path.parents:
        raise RuntimeError("report index is outside immutable run evidence")
    report = json.loads(path.read_text())
    if report["stage"] != stage:
        raise RuntimeError("report index stage mismatch")
    return path, report


def source_state(root, frozen):
    return dict(head=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
                source_sha256={name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                               for name in frozen["source_sha256"]})


def proc(pid):
    try:
        data = Path("/proc", str(pid), "stat").read_text()
        fields = data[data.rfind(")") + 2:].split()
        return dict(pid=int(pid), ppid=int(fields[1]), pgid=int(fields[2]),
                    session=int(fields[3]), start_ticks=int(fields[19]))
    except (OSError, ValueError, IndexError):
        return None


def resources():
    # PID metadata only: no command lines, environ, file targets, or object dumps.
    processes = [item for path in Path("/proc").iterdir()
                 if path.name.isdecimal() and (item := proc(path.name)) is not None]
    descendants, parents = [], {os.getpid()}
    while True:
        children = [item for item in processes
                    if item["ppid"] in parents and item["pid"] not in parents]
        if not children:
            break
        descendants.extend(children)
        parents.update(item["pid"] for item in children)
    return dict(runner=proc(os.getpid()), descendants=sorted(descendants, key=lambda item: item["pid"]),
                fd_count=len(os.listdir("/proc/self/fd")),
                thread_count=len(os.listdir("/proc/self/task")),
                python_threads=sorted(thread.ident for thread in threading.enumerate()
                                      if thread.ident is not None))


def flatten(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from flatten(test)
        else:
            yield test


def redact(text, test):
    for secret in getattr(test, "secret_values", ()):
        text = text.replace(secret, "[SYNTHETIC_REDACTED]")
    return text


class EvidenceResult(unittest.TextTestResult):
    def __init__(self, stream, descriptions, verbosity, *, stage):
        super().__init__(stream, descriptions, verbosity)
        self.stage, self.records, self.by_id = stage, [], {}
        self.pending, self.owned = {}, {}

    def startTest(self, test):
        super().startTest(test)
        row = dict(id=test.id(), status="running", started_monotonic=time.monotonic(),
                   resources_before=resources(), diagnostics=[], failure_files=[])
        self.records.append(row)
        self.by_id[test.id()] = row

    def fixture_snapshot(self, test):
        root = getattr(test, "root", None)
        if root is None or not root.is_dir() or root.is_symlink():
            return
        # The allowlist contains only logs emitted by the synthetic fixture.
        paths = [*root.glob("launcher-*.stdout"), *root.glob("logs/*.log"),
                 *root.glob("logs/*.jsonl")]
        captured, remaining = {}, MAX_CASE
        for path in sorted(paths):
            if path.is_symlink() or not path.is_file() or root not in path.resolve().parents:
                continue
            with path.open("rb") as stream:
                raw = stream.read(min(MAX_FILE, remaining))
            captured[str(path.relative_to(root))] = redact(raw.decode("utf-8", errors="replace"), test)
            remaining -= len(raw)
            if remaining <= 0:
                break
        self.pending[test.id()] = captured
        lifecycle = []
        for relative, text in captured.items():
            if not relative.startswith("launcher-"):
                continue
            events = []
            for line in text.splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict) and event.get("component") == "supervisor":
                    events.append(event)
            stops = [event for event in events if event.get("event") == "stop_requested"]
            finished = [event for event in events if event.get("event") == "finished"]
            lifecycle.append(dict(log=relative, stop_requests=len(stops),
                forced_kills=sum(event.get("event") == "forced_kill" for event in events),
                join_timeouts=sum(event.get("event") == "join_timeout" for event in events),
                finished_exit_codes=[event.get("exit_code") for event in finished],
                stop_to_finished_seconds=(finished[-1]["monotonic_seconds"] -
                    stops[-1]["monotonic_seconds"]) if stops and finished else None))
        self.by_id[test.id()]["supervisor_lifecycle"] = lifecycle
        pids = {process.pid for process, _ in getattr(test, "launchers", ())}
        for text in captured.values():
            for line in text.splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("event") == "started" and \
                        isinstance(row.get("pid"), int):
                    pids.add(row["pid"])
        # Birth/PGID metadata exists only if /proc still contains this PID at
        # snapshot time; exited historical processes may have no such metadata.
        owned = self.owned.setdefault(test.id(), {})
        for pid in pids:
            if pid not in owned or owned[pid] is None:
                owned[pid] = proc(pid)

    def preserve_failure(self, test):
        self.fixture_snapshot(test)  # Called before tearDown by addFailure/addError.
        destination = (RUN_DIR / "failures" / test._testMethodName /
                       ("event-" + str(len(self.by_id[test.id()]["diagnostics"])).zfill(4)))
        files = []
        for relative, text in self.pending.get(test.id(), {}).items():
            path = destination / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x") as stream:
                stream.write(text)
            files.append(str(path.relative_to(CACHE)))
        self.by_id[test.id()]["failure_files"].extend(files)

    def _exc_info_to_string(self, err, test):
        return redact(super()._exc_info_to_string(err, test), test)

    def diagnostic(self, test, status, err=None, message=None):
        row = self.by_id[test.id()]
        row["status"] = status
        detail = dict(kind=status)
        if err is not None:
            detail["traceback"] = redact(self._exc_info_to_string(err, test), test)
        if message is not None:
            detail["message"] = message
        row["diagnostics"].append(detail)
        self.preserve_failure(test)

    def addSuccess(self, test):
        super().addSuccess(test)
        if self.by_id[test.id()]["status"] == "running":
            self.by_id[test.id()]["status"] = "passed"

    def addFailure(self, test, err):
        self.diagnostic(test, "failure", err)
        super().addFailure(test, err)

    def addError(self, test, err):
        self.diagnostic(test, "error", err)
        super().addError(test, err)

    def addSubTest(self, test, subtest, err):
        if err is not None:
            self.diagnostic(test, "subtest_failure", err, str(subtest))
        super().addSubTest(test, subtest, err)

    def addSkip(self, test, reason):
        self.diagnostic(test, "skipped", message=reason)
        super().addSkip(test, reason)

    def addExpectedFailure(self, test, err):
        self.diagnostic(test, "expected_failure", err)
        super().addExpectedFailure(test, err)

    def addUnexpectedSuccess(self, test):
        self.diagnostic(test, "unexpected_success")
        super().addUnexpectedSuccess(test)

    def stopTest(self, test):
        row = self.by_id[test.id()]
        row.update(finished_monotonic=time.monotonic(), resources_after=resources())
        row["duration_seconds"] = row["finished_monotonic"] - row["started_monotonic"]
        row["owned_pids"] = sorted(self.owned.get(test.id(), {}))
        row["owned_pids_without_birth_metadata"] = sorted(pid for pid, item in
            self.owned.get(test.id(), {}).items() if item is None)
        row["owned_pids_still_alive"] = [before for before in self.owned.get(test.id(), {}).values()
            if before is not None and (after := proc(before["pid"])) is not None
            and after["start_ticks"] == before["start_ticks"]]
        groups = {item["pgid"] for item in self.owned.get(test.id(), {}).values()
                  if item is not None and item["pgid"] != os.getpgrp()}
        row["owned_process_groups"] = sorted(groups)
        row["owned_group_members_still_alive"] = [item for path in Path("/proc").iterdir()
            if path.name.isdecimal() and (item := proc(path.name)) is not None
            and item["pgid"] in groups]
        row["resources_restored"] = (
            row["resources_after"]["fd_count"] == row["resources_before"]["fd_count"] and
            row["resources_after"]["thread_count"] == row["resources_before"]["thread_count"] and
            row["resources_after"]["descendants"] == row["resources_before"]["descendants"] and
            not row["owned_pids_still_alive"] and not row["owned_group_members_still_alive"])
        self.pending.pop(test.id(), None)
        super().stopTest(test)


def run_stage(module, root, frozen, stage):
    loader = unittest.TestLoader()
    selected_class = module.RestartBudgetTest if stage == "policy" else module.ServiceSupervisorTest
    suite = loader.loadTestsFromTestCase(selected_class)
    expected = sorted(module.__name__ + "." + name + "." + method
        for name, methods in frozen["inventory"].items()
        if name == selected_class.__name__ for method in methods)
    actual = [test.id() for test in flatten(suite)]
    if sorted(actual) != expected or len(actual) != len(set(actual)):
        raise RuntimeError("loaded suite differs from frozen unique case inventory")
    output = io.StringIO()
    result_factory = lambda *args: EvidenceResult(*args, stage=stage)
    runner = unittest.TextTestRunner(stream=output, verbosity=2, resultclass=result_factory)
    # Capture logs before fixture tearDown removes its TemporaryDirectory.
    # Test logic, teardown, cleanup, and exception propagation are unchanged.
    original_teardown = module.ServiceSupervisorTest.tearDown
    active = {}
    def before_cleanup(test):
        active["result"].fixture_snapshot(test)
        return original_teardown(test)
    module.ServiceSupervisorTest.tearDown = before_cleanup
    original_make_result = runner._makeResult
    def make_result():
        result = original_make_result()
        active["result"] = result
        return result
    runner._makeResult = make_result
    before = source_state(root, frozen)
    resource_before = resources()
    try:
        result = runner.run(suite)
    finally:
        module.ServiceSupervisorTest.tearDown = original_teardown
    after = source_state(root, frozen)
    resource_after = resources()
    passed = (result.wasSuccessful() and not result.skipped and not result.expectedFailures and
              not result.unexpectedSuccesses and result.testsRun == len(expected) and
              all(row["status"] == "passed" and row["resources_restored"] for row in result.records) and
              before == after == dict(head=frozen["head"], source_sha256=frozen["source_sha256"]) and
              resource_before["fd_count"] == resource_after["fd_count"] and
              resource_before["thread_count"] == resource_after["thread_count"] and
              resource_before["descendants"] == resource_after["descendants"])
    report = dict(stage=stage, scope="pure policy tests" if stage == "policy" else
                  "synthetic executable fixtures; not real service acceptance",
                  child_base_head=frozen["head"], integrated_into_parent_worktree=False,
                  runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  passed=passed, expected_inventory=expected, expected_count=len(expected),
                  actual_inventory=actual, tests_run=result.testsRun, skips=len(result.skipped),
                  failures=len(result.failures), errors=len(result.errors),
                  expected_failures=len(result.expectedFailures), unexpected_successes=len(result.unexpectedSuccesses),
                  source_before=before, source_after=after, resources_before=resource_before,
                  resources_after=resource_after, cases=result.records,
                  pid_birth_metadata_scope="Only PIDs still present in /proc at snapshot time; "
                  "historical exited PIDs may lack birth identity and PGID. Original "
                  "assert_joined checks and runner descendant/FD/thread checks are retained.")
    with (RUN_DIR / "unittest.txt").open("x") as stream:
        stream.write(output.getvalue())
    report_path = RUN_DIR / "results.json"
    write_json(report_path, report, exclusive=True)
    write_json(CACHE / (stage + "-latest-index.json"),
               dict(report=str(report_path.relative_to(CACHE))))
    return report


def main():
    global RUN_DIR
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--stage", choices=("policy", "fixtures"), required=True)
    args = parser.parse_args()
    os.umask(0o077)
    frozen = json.loads(MANIFEST.read_text())
    root = Path(frozen["root"]).resolve()
    expected = dict(head=frozen["head"], source_sha256=frozen["source_sha256"])
    if source_state(root, frozen) != expected:
        raise RuntimeError("child worktree HEAD/source freeze mismatch; no tests started")
    runner_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    if args.stage == "fixtures":
        latest_policy = latest_report("policy")
        if latest_policy is None:
            raise RuntimeError("successful policy index required before fixtures")
        policy_path, policy = latest_policy
        if not policy["passed"] or policy["source_after"] != expected or \
                policy["runner_sha256"] != runner_sha or policy["tests_run"] != 7:
            raise RuntimeError("matching successful 7-case policy stage required before fixtures")
    run_name = (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ") +
                "-" + str(os.getpid()) + "-" + args.stage)
    (CACHE / "runs").mkdir(exist_ok=True)
    RUN_DIR = CACHE / "runs" / run_name
    RUN_DIR.mkdir(mode=0o700)  # Exclusive: a collision must fail, never reuse evidence.
    spec = importlib.util.spec_from_file_location(
        "day36_supervisor_validation_tests", root / "tests/lobby/ServiceSupervisorTest.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    module.ROOT = root  # Mirror the original script's --repo-root semantics explicitly.
    report = run_stage(module, root, frozen, args.stage)
    reports = []
    case_ids = []
    for stage in ("policy", "fixtures"):
        latest = latest_report(stage)
        if latest is not None:
            path, item = latest
            if item["source_after"] == expected and item["runner_sha256"] == runner_sha:
                reports.append(dict(stage=stage, report=str(path), passed=item["passed"],
                                    tests_run=item["tests_run"], expected_count=item["expected_count"],
                                    skips=item["skips"]))
                case_ids.extend(item["actual_inventory"])
    expected_union = sorted(module.__name__ + "." + name + "." + method
        for name, methods in frozen["inventory"].items() for method in methods)
    complete = len(reports) == 2 and all(item["passed"] for item in reports)
    unique_union = len(case_ids) == len(set(case_ids)) and sorted(case_ids) == expected_union
    summary = dict(stages=reports, union_inventory=case_ids, expected_union=expected_union,
                   passed=complete and unique_union, unique_union_verified=unique_union,
                   child_base_head=frozen["head"], integrated_into_parent_worktree=False,
                   full_day36_acceptance=False)
    summary_path = RUN_DIR / "summary.json"
    write_json(summary_path, summary, exclusive=True)
    write_json(CACHE / "summary-latest-index.json",
               dict(report=str(summary_path.relative_to(CACHE))))
    print(json.dumps(dict(stage=args.stage, passed=report["passed"],
                         tests_run=report["tests_run"], full_day36_acceptance=False)))
    return 0 if report["passed"] and (args.stage == "policy" or summary["passed"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())

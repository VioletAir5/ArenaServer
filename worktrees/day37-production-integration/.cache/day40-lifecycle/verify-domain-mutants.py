"""Compile one lifecycle rule change at a time against the ordinary domain assertions."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time

root = Path.cwd()
evidence = Path(sys.argv[1]).resolve()
cases_directory = evidence / "mutants"
cases_directory.mkdir(mode=0o700)
test_source = root / "tests/domain/LifecycleTest.cpp"
gtest_root = Path("/home/wzt/ArenaServer/build/_deps/googletest-src/googletest")
library = root / ".cache/release/lib"
paths = {"domain": root / "domain/include/arena/domain",
         "shared": root / "shared/include/state"}

rules = [
    ("ticket_reserve", "Ticket", "Queued", "Reserve", "Reserved", "Queued"),
    ("ticket_reservation_release", "Ticket", "Reserved", "ReleaseReservation", "Queued", "Reserved"),
    ("ticket_assignment", "Ticket", "Reserved", "Assign", "Assigned", "Cancelled"),
    ("ticket_cancel_queued", "Ticket", "Queued", "Cancel", "Cancelled", "Expired"),
    ("ticket_timeout_queued", "Ticket", "Queued", "DeadlineExpired", "Expired", "Cancelled"),
    ("ticket_alloc_failure", "Ticket", "Reserved", "AllocationFailed", "Failed", "Expired"),
    ("session_transport_loss", "Session", "Online", "TransportLost", "Detached", "Revoked"),
    ("session_resume", "Session", "Detached", "ResumeAuthorized", "Online", "Detached"),
    ("session_lease_online", "Session", "Online", "LeaseExpired", "Expired", "Revoked"),
    ("session_lease_detached", "Session", "Detached", "LeaseExpired", "Expired", "Revoked"),
    ("session_revoke_online", "Session", "Online", "Revoke", "Revoked", "Expired"),
    ("room_ready", "Room", "Forming", "MembersReady", "Ready", "Forming"),
    ("room_lose_readiness", "Room", "Ready", "ReadinessLost", "Forming", "Ready"),
    ("room_start", "Room", "Ready", "StartBattle", "Running", "Ready"),
    ("room_finish_battle", "Room", "Running", "BattleEnded", "Forming", "Running"),
    ("room_close", "Room", "Closing", "CloseCompleted", "Closed", "Closing"),
]
guards = [
    ("apply_wrong_thread", r"if \(std::this_thread::get_id\(\) != m_owner\)"),
    ("apply_invalid_event", r"if \(!detail::contains\(Definition::events, event\)\)"),
    ("apply_stale_revision", r"if \(expectedRevision != m_revision\)"),
    ("apply_overflow", r"if \(m_revision ==\s*std::numeric_limits<std::uint64_t>::max\(\)\)"),
]

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()

def change(text, pattern, replacement):
    replaced, count = re.subn(pattern, replacement, text)
    assert count == 1, (pattern, count)
    return replaced

def prepare_mutants():
    for name, model, frm, event, before, after in rules:
        filename = model + ".h"
        text = (paths["domain"] / filename).read_text()
        pattern = rf"\b(State::{frm},\s*Event::{event},\s*State::){before}\b"
        yield name, "domain", filename, change(text, pattern, rf"\g<1>{after}"), {
            "model": model, "from": frm, "event": event, "expected_destination": before,
            "mutated_destination": after}
    for name, pattern in guards:
        filename = "OwnedStateMachine.h"
        header = (paths["shared"] / filename).read_text()
        p = header.index("    Result apply(")
        text = header[:p] + change(header[p:], pattern, "if (false)")
        yield name, "shared", filename, text, {"removed_apply_guard": name}

def run_case(case):
    name, group, filename, altered, mutation = case
    folder = cases_directory / name
    folder.mkdir(mode=0o700)
    domain = folder / "include/domain/arena/domain"
    shared = folder / "include/shared/state"
    shutil.copytree(paths["domain"], domain)
    shutil.copytree(paths["shared"], shared)
    mutated = None
    if altered is not None:
        mutated = (domain if group == "domain" else shared) / filename
        mutated.write_text(altered)
    selected = folder / "test"
    args = ["/usr/bin/g++-15", "-std=gnu++23", "-O0", "-pthread", "-no-pie",
            "-I", str(folder / "include/domain"), "-I", str(folder / "include/shared"),
            "-isystem", str(gtest_root / "include"), str(test_source),
            str(library / "libgtest_main.a"), str(library / "libgtest.a"), "-o", str(selected)]
    with (folder / "compile.log").open("w") as output:
        compilation = subprocess.run(args, stdout=output, stderr=subprocess.STDOUT, timeout=60)
    result = {"name": name, "mutation": mutation, "compile_status": compilation.returncode,
              "compile_log_sha256": sha(folder / "compile.log")}
    if mutated is not None:
        result["mutated_header_sha256"] = sha(mutated)
    if compilation.returncode:
        result["classification"] = "compile_error"
        return result
    result["test_binary_sha256"] = sha(selected)
    with (folder / "test.log").open("w") as output:
        execution = subprocess.run([selected, "--gtest_color=no"], stdout=output, stderr=subprocess.STDOUT, timeout=20)
    output = (folder / "test.log").read_text()
    failures = sorted(set(re.findall(r"^\[\s+FAILED\s+\] ([^ \n]+\.[^ \n]+)", output, re.MULTILINE)))
    result.update(test_status=execution.returncode, failing_assertions=failures, test_log_sha256=sha(folder / "test.log"))
    result["classification"] = ("killed_by_assertion" if execution.returncode == 1 and failures else
                                "survived" if execution.returncode == 0 else "unqualified_failure")
    return result

started = time.monotonic()
source = git("rev-parse", "HEAD")
assert git("status", "--porcelain") == ""
inputs = [test_source, *paths["domain"].glob("*.h"), *paths["shared"].glob("*.h"),
          library / "libgtest.a", library / "libgtest_main.a", Path(__file__)]
before = {str(path): sha(path) for path in inputs}
report = {"source_commit": source, "input_sha256": before, "mutants": [],
          "scope": "One behavior change in an isolated header copy per mutant. Compile errors, crashes and infrastructure errors do not count as detected mutations."}
try:
    report["baseline"] = run_case(("baseline", None, None, None, None))
    assert report["baseline"]["classification"] == "survived"
    mutants = list(prepare_mutants())
    assert len(mutants) == len({case[0] for case in mutants}) == 20
    with ThreadPoolExecutor(max_workers=4) as pool:
        for case in pool.map(run_case, mutants):
            print(case["name"], case["classification"], flush=True)
            report["mutants"].append(case)
    report["killed"] = sum(case["classification"] == "killed_by_assertion" for case in report["mutants"])
    report["valid_runtime_mutants"] = sum(case["classification"] in ("killed_by_assertion", "survived") for case in report["mutants"])
    report["status"] = ("passed" if report["killed"] >= 18 and report["valid_runtime_mutants"] == 20
                        else "measured_below_gate")
    assert git("rev-parse", "HEAD") == source and not git("status", "--porcelain")
    assert {str(path): sha(path) for path in inputs} == before
finally:
    report["elapsed_seconds"] = time.monotonic() - started
    (evidence / "domain-mutation.json").write_text(json.dumps(report, indent=2) + "\n")
    print("evidence", evidence / "domain-mutation.json", flush=True)

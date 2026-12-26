"""Exercise planned role replacement against a fresh private production match per trial."""
import argparse
from collections import Counter
import concurrent.futures
import hashlib
import json
from pathlib import Path
import signal
import subprocess
import sys
import time

SOURCE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(SOURCE / "tests/lobby"))
from SupervisedProcessIntegrationTest import (
    PlannedRestartAcceptance, ROLES, SANITIZER, bounded_text, require, trace_locations)
from AuthProcessIntegrationTest import health_http
from ServiceStackFixture import ServiceStack

REWARD_SQL = """
SELECT l.player_id, l.item_id, l.quantity
FROM arena.asset_ledger AS l
JOIN arena.settlement AS s ON s.settlement_id = l.settlement_id
WHERE s.match_id = %s
ORDER BY l.player_id, l.item_id
"""

SETTLEMENT_SQL = """
SELECT state, (SELECT COUNT(*) FROM arena.outbox WHERE settlement_id = s.settlement_id)
FROM arena.settlement AS s
WHERE match_id = %s
"""


class Trial(PlannedRestartAcceptance):
    def __init__(self, args, storage):
        super().__init__(args)
        self.rotate_storage = storage

    def durable_snapshot(self, expected_balances):
        require(self.alice.result(self.match) == self.bob.result(self.match) == self.terminal_result,
                "settlement replay changed the public result")
        require(self.alice.query()["room"] == self.bob.query()["room"] == 0,
                "settled participants retained a live room binding")
        rows = self.query(SETTLEMENT_SQL, (self.match,))
        require(rows == [("committed", 1)], "durable settlement/outbox cardinality changed")
        ledger = self.query(REWARD_SQL, (self.match,))
        require(ledger == [(42, 1, 10), (43, 1, 10)], "settlement reward ledger changed")
        require(self.balances() == expected_balances, "durable settlement balances changed")
        return dict(committed_settlements=len(rows), outbox=int(rows[0][1]),
                    reward_receipts=len(ledger), exactly_once_rewards=True, active_player_room_bindings=0)

    def restart_storage_after_commit(self, expected_balances):
        role = "storage"
        self.report["current_case"] = "planned_restart_storage_after_commit"
        before = self.sample("before-storage")
        birth = self.report["physical_process_samples"][-1]["roles"][role]["start_ticks"]
        started = time.monotonic()
        row = dict(role=role, old_pid=before[role], signal="SIGTERM",
                   started=started, active_room_owner=False, passed=False)
        self.report["planned_restarts"].append(row)
        self.owned_stop(before[role], birth)
        self.until(lambda: any(event.get("event")=="recovered" and event.get("role")==role and
                               event.get("pid")!=before[role] for event in self.rows()),
                   "Storage replacement readiness", 10)
        after = self.sample("after-storage")
        require(after[role] != before[role] and
                all(after[other]==before[other] for other in ROLES if other != role),
                "Storage stop replaced an unrelated role")
        exits = [event for event in self.rows() if event.get("event")=="unexpected_exit" and
                 event.get("role")==role and event.get("pid")==before[role]]
        require(len(exits)==1 and exits[0]["exit_code"]==0, "Storage did not drain normally")
        row.update(new_pid=after[role], exit_code=0, bystanders_preserved=True,
                   ready_ms=(time.monotonic()-started)*1000)
        self.until(lambda: health_http(self.ports["gateway-health"], "/health/ready")[0] == 200,
                   "Gateway health after Storage replacement", max(0, started+10-time.monotonic()))
        row["durable_after_restart"] = self.durable_snapshot(expected_balances)
        row["business_recovery_ms"] = (time.monotonic()-started)*1000
        require(row["business_recovery_ms"] <= 10000, "Storage recovery exceeded ten seconds")
        row["passed"] = True

    def run(self):
        self.validate_artifacts()
        self.report["current_case"] = "private_database_preparation"
        self.prepare_database()
        initial_balances = self.balances()
        self.report["current_case"] = "production_launcher_startup_and_match"
        self.start_supervisor()
        self.report["journey"] = self.unchanged_journey()
        self.secrets += (self.alice_grant["token"].decode(), self.bob_grant["token"].decode())
        order = ["auth", "lobby", "gateway"]
        for role in order:
            self.restart(role)
        owner = self.route().owner.split(":")[0]
        require(owner in self.room_roles, "canonical route lacks a real owner")
        if not self.rotate_storage:
            bystander = next(role for role in self.room_roles if role != owner)
            self.restart(bystander)
            require(self.route().owner.split(":")[0] == owner, "bystander restart moved the route")
            order.append(bystander)
        self.restart(owner, owner=True)
        order.append(owner)
        require(self.balances() == initial_balances, "assets changed before settlement commit")
        self.report["current_case"] = "natural_settlement"
        self.report["settlement"] = self.actual_settlement()
        expected = {player: initial_balances.get(player, 0)+10 for player in (42, 43)}
        self.report["durable"] = self.durable_snapshot(expected)
        if self.rotate_storage:
            self.restart_storage_after_commit(expected)
            order.append("storage")
        rows = self.rows()
        admissions = [event for event in rows if event.get("event")=="restart_budget_admitted"]
        require([event["role"] for event in admissions] == order and
                all(event["window_used"] <= 5 for event in admissions),
                "production restart budget was bypassed")
        self.report["current_case"] = "graceful_stop_and_fd_cleanup"
        self.report["restart_budget_peak"] = max(event["window_used"] for event in admissions)
        self.stop_supervisor(order)

    def close(self):
        for peer in self.peers:
            try:
                peer.close()
            except OSError:
                pass
        if self.supervisor is not None and self.supervisor.poll() is None:
            self.supervisor.send_signal(signal.SIGTERM)
            self.supervisor.wait(timeout=55)
        # This runner sends only orderly SIGTERM. The fixture never launches
        # manual service children, so their stop hooks are inert.
        if self.supervisor is not None:
            self.lifecycle_starts()
            require(not any(Path("/proc", str(row["pid"])).exists() for row in self.owned_history),
                    "private Supervisor left an owned process")
        if self.cluster.log.exists():
            self.retain_log("postgres", bounded_text(self.cluster.log))
        ServiceStack.close(self)
        for path in self.run_log_paths():
            text = bounded_text(path)
            self.assert_no_secrets(text)
            require(not SANITIZER.search(text), "owned services reported a sanitizer failure")


def hash_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def child(args):
    build = SOURCE / ".cache/release"
    pg = SOURCE.parents[2] / ".cache/postgresql14/root/usr"
    options = argparse.Namespace(
        repository_root=SOURCE, report=args.output, descriptor=build/"shared/generated/rpc.desc",
        auth=build/"services/auth/ArenaAuth", lobby=build/"services/lobby/ArenaLobby",
        gateway=build/"services/gateway/app/ArenaServer", room=build/"services/room/worker/ArenaRoom",
        pg_bin=pg/"lib/postgresql/14/bin", pg_share=pg/"share/postgresql/14", pg_lib=pg/"lib/x86_64-linux-gnu")
    test = None
    report = dict(passed=False)
    started = time.monotonic()
    try:
        test = Trial(options, args.number % 2 == 0)
        report = test.report
        test.run()
    except (Exception, KeyboardInterrupt) as err:
        report.update(passed=False, error=type(err).__name__, failure_traceback=trace_locations(err))
    finally:
        if test is not None:
            try:
                test.close()
            except (Exception, KeyboardInterrupt) as err:
                report.update(passed=False, cleanup_error=type(err).__name__,
                              cleanup_traceback=trace_locations(err))
        report.update(number=args.number, elapsed_seconds=time.monotonic()-started)
        output = json.dumps(report, indent=2)+"\n"
        if test is not None:
            test.assert_no_secrets(output)
        args.output.write_text(output)
    return int(not report["passed"])


def rollback_free_summary(root, trials):
    clean = []
    issues = []
    by_role = Counter()
    max_recovery_ms = 0
    max_stale_rejection_ms = 0
    for path, code in trials:
        trial = json.loads(path.read_text()) if path.is_file() else {}
        row = dict(path=str(path), returncode=code, sha256=hash_file(path) if path.is_file() else None,
                   case=trial.get("current_case"), error=trial.get("error"),
                   cleanup_error=trial.get("cleanup_error"))
        if (code != 0 or not trial.get("passed") or not trial.get("cluster_cleaned")
                or trial.get("forced_kills") or trial["parent_fd_baseline"] != trial["parent_fd_final"]):
            issues.append(row)
            continue
        restarts = trial["planned_restarts"]
        require(len(restarts)==5 and all(r["passed"] and r["exit_code"]==0 for r in restarts),
                "trial did not qualify all five expected restarts")
        require(len(trial["supervisor_owned_history"])==11, "test did not observe all owned process identities")
        require(trial["graceful_gateway_stops"]==2 and trial["stop_counters"]["lobby"]["room_indexes"]==0,
                "drain counters do not prove lifetime cleanup")
        owner = [r for r in restarts if r["active_room_owner"]]
        require(len(owner)==1 and owner[0]["new_owner_epoch"]>owner[0]["old_owner_epoch"] and
                owner[0]["stale_epoch_rejected_ms"]<=30000, "canonical Room epoch was not fenced")
        require(trial["durable"]==dict(committed_settlements=1,outbox=1,reward_receipts=2,
                                      exactly_once_rewards=True,active_player_room_bindings=0),
                "settlement state was not qualified")
        require(all(row.get("durable_after_restart")==trial["durable"] for row in restarts if row["role"]=="storage"),
                "Storage handoff did not preserve settlement receipts")
        max_stale_rejection_ms = max(max_stale_rejection_ms, owner[0]["stale_epoch_rejected_ms"])
        max_recovery_ms = max(max_recovery_ms, *(r["business_recovery_ms"] for r in restarts))
        by_role.update(r["role"] for r in restarts)
        clean.append(row)
    return dict(qualified_trials=len(clean), trials=clean, failures=issues, by_role=by_role,
                max_business_recovery_ms=max_recovery_ms, max_stale_epoch_rejection_ms=max_stale_rejection_ms,
                qualified_planned_restarts=sum(by_role.values()))


def matrix(args):
    assert args.output.is_dir() and args.output.resolve()==Path(__file__).parent.resolve()
    before = subprocess.check_output(["git","-C",str(SOURCE),"rev-parse","HEAD"],text=True).strip()
    tracked_clean = lambda: not subprocess.check_output(["git","-C",str(SOURCE),"status","--porcelain"])
    assert tracked_clean()
    files = (
        "tools/runtime/RunServices.py", "tests/lobby/ServiceStackFixture.py",
        "tests/lobby/SupervisedProcessIntegrationTest.py","tests/lobby/LobbyProcessIntegrationTest.py",
        "services/storage/server.py", ".cache/release/services/auth/ArenaAuth",
        ".cache/release/services/lobby/ArenaLobby", ".cache/release/services/gateway/app/ArenaServer",
        ".cache/release/services/room/worker/ArenaRoom", ".cache/release/shared/generated/rpc.desc",
    )
    pins = {name: hash_file(SOURCE/name) for name in files}
    def launch(i):
        output = args.output/f"trial-{i:02d}.json"
        log = output.with_suffix(".runner.log")
        with log.open("xb") as stream:
            process = subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),"trial",
               "--output",str(output),"--number",str(i)], stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
               cwd=SOURCE)
        print(f"trial {i:02d} terminal exit={process.returncode}",flush=True)
        return output,process.returncode
    assert 1<=args.jobs<=4 and 1<=args.trials<=20
    assert not (args.output/"summary.json").exists()
    started=time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results=list(pool.map(launch, range(1,args.trials+1)))
    summary=rollback_free_summary(args.output,results)
    pins_match = before==subprocess.check_output(["git","-C",str(SOURCE),"rev-parse","HEAD"],text=True).strip() and \
        tracked_clean() and all(hash_file(SOURCE/name)==digest for name,digest in pins.items())
    summary.update(revision=before, artifact_hashes=pins, source_and_artifact_hashes_unchanged=pins_match,
                   requested_trials=args.trials, concurrent_private_stacks=args.jobs,
                   elapsed_seconds=time.monotonic()-started, passed=pins_match and summary["qualified_trials"]==args.trials)
    (args.output/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps({key:summary[key] for key in (
        "passed","qualified_trials","qualified_planned_restarts","by_role","elapsed_seconds")}),flush=True)
    return int(not summary["passed"])


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=("trial","matrix"))
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--number",type=int)
    parser.add_argument("--trials",type=int,default=20)
    parser.add_argument("--jobs",type=int,default=3)
    args=parser.parse_args()
    return child(args) if args.mode=="trial" else matrix(args)


if __name__ == "__main__":
    raise SystemExit(main())

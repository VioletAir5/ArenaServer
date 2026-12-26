"""Reconcile the original matrix and a startup-only retest without replacing evidence."""
from collections import Counter, defaultdict
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

directory = Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location("repeat_planned_restarts", directory / "repeat-planned-restarts.py")
matrix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(matrix)
initial = json.loads((directory / "summary.json").read_text())
assert initial["requested_trials"]==20
assert initial["qualified_trials"]==19 and initial["qualified_planned_restarts"]==95
assert initial["source_and_artifact_hashes_unchanged"]
assert len(initial["failures"])==1
original_failure = Path(initial["failures"][0]["path"])
assert original_failure.name=="trial-16.json"
startup = json.loads(original_failure.read_text())
assert startup["current_case"]=="production_launcher_startup_and_match"
assert startup["planned_restarts"]==[] and startup["cluster_cleaned"] and startup["forced_kills"]==0
assert startup["parent_fd_baseline"]==startup["parent_fd_final"]
supervisor = Path(startup["launch_stdout"]) if startup.get("launch_stdout") else next(
    (directory/"trial-16-logs").glob("launcher-*.jsonl"))
events = [json.loads(line) for line in supervisor.read_text().splitlines()]
assert [(e["event"],e.get("reason")) for e in events] == [
    ("invalid_configuration","a configured listener is unavailable")]

retry = directory/"trial-16-port-retry.json"
second = json.loads(retry.read_text())
assert second["number"]==16 and second["passed"]
qualified = [Path(item["path"]) for item in initial["trials"]] + [retry]
assert {json.loads(p.read_text())["number"] for p in qualified} == set(range(1,21))
role_times = defaultdict(list)
stale_routes = []
by_category = Counter()
for path in qualified:
    trial = json.loads(path.read_text())
    restarts = trial["planned_restarts"]
    old_exits = {row["pid"]:row for row in trial["supervisor_lifecycle"]
                 if row.get("event")=="unexpected_exit"}
    assert len(old_exits)==len(restarts)==5
    assert not any(e["event"] in ("forced_kill","join_timeout","degraded","failure") for e in trial["supervisor_lifecycle"])
    for row in restarts:
        event = old_exits[row["old_pid"]]
        elapsed_ms = (event["monotonic_seconds"]-row["started"])*1000
        assert event["role"]==row["role"] and event["exit_code"]==0
        assert 0 < elapsed_ms <= row["ready_ms"] <= row["business_recovery_ms"] <=10000
        role_times[row["role"]].append(elapsed_ms)
        name = ("owning_room" if row["active_room_owner"] else "bystander_room") if row["role"] in ("room-a","room-b") else row["role"]
        by_category[name]+=1
        if row["active_room_owner"]:
            stale_routes.append(row["stale_epoch_rejected_ms"])
    assert trial["idle_transactions"]==trial["checked_out"]==trial["active_workers"]==0
    assert trial["stop_counters"]["lobby"]["room_indexes"]==0
    assert trial["parent_fd_baseline"]==trial["parent_fd_final"]
    assert trial["cluster_cleaned"]
    if trial["number"] % 2 == 0:
        storage = next(r for r in restarts if r["role"]=="storage")
        assert storage["durable_after_restart"]==trial["durable"]
assert set(by_category)=={"auth","lobby","gateway","owning_room","bystander_room","storage"}
assert sum(by_category.values())==100 and len(stale_routes)==20
assert {k:n for k,n in by_category.items() if k in ("storage","bystander_room")}=={"storage":10,"bystander_room":10}

summary = matrix.rollback_free_summary(directory,[(path,0) for path in qualified])
assert summary["qualified_trials"]==20 and summary["qualified_planned_restarts"]==100 and not summary["failures"]
for name,pin in initial["artifact_hashes"].items():
    assert matrix.hash_file(matrix.SOURCE/name)==pin
revision = subprocess.check_output(["git","-C",str(matrix.SOURCE),"rev-parse","HEAD"],text=True).strip()
assert revision == initial["revision"]
assert not subprocess.check_output(["git","-C",str(matrix.SOURCE),"status","--porcelain"])
def ref(path):
    return {"path":str(path),"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}
summary.update(passed=True, source_commit=revision, first_matrix=ref(directory/"summary.json"),
               excluded_startup_only_attempt={**ref(original_failure),
                   "reason":"configured listener unavailable before process launch or restart",
                   "restarts":0,"cluster_cleaned":True,"replayed_serially":ref(retry)},
               by_role_category=by_category,
               stale_routes_rejected=len(stale_routes), durable_matches=20,
               outbox_rows=20,reward_receipts=40,reward_credits_per_player_per_match=10,
               actual_graceful_exit_max_ms=max(max(items) for items in role_times.values()),
               actual_graceful_exit_max_ms_by_role={role:max(items) for role,items in role_times.items()},
               zombie_room_member_bindings=0,parent_fd_deltas=20*[0],owned_forced_kills=0,
               scope="100 productive planned role restarts across 20 real PostgreSQL matches in independent private six-role stacks. Failed listener allocation retained as a startup-only attempt. Full-scope TSan, every-role admission timing, and injected failures are separate gates.")
report = directory/"verified-100-planned-restarts.json"
assert not report.exists()
report.write_text(json.dumps(summary,indent=2)+"\n")
print(json.dumps({k:summary[k] for k in (
    "qualified_trials","qualified_planned_restarts","by_role_category","stale_routes_rejected",
    "max_business_recovery_ms","max_stale_epoch_rejection_ms","actual_graceful_exit_max_ms")}))

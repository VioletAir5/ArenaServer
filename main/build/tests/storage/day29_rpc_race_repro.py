#!/usr/bin/env python3
"""Tight real-PG reproduction of the concurrent result oracle; at most 8 cases."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import threading
import re
import time
sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT),str(ROOT/"tests/storage")]
from StorageMigrationTest import Cluster
from StorageRpcTest import Acceptance

args=argparse.Namespace(repository_root=ROOT,
    pg_bin=ROOT/".cache/postgresql14/root/usr/lib/postgresql/14/bin",
    pg_share=ROOT/".cache/postgresql14/root/usr/share/postgresql/14",pg_lib=None,
    descriptor=ROOT/"build/shared/generated/rpc.desc",native_probe=None)
report=dict(passed=False, rounds=[], captured_at=datetime.now(timezone.utc).isoformat())
cluster=Cluster(args)
test=Acceptance(args,cluster)
halt=threading.Event()
observations=[]
def role(query):
    text=query.lower()
    for table in ("game_match","match_player","settlement","inventory","asset_ledger","outbox","runtime_ids"):
        if "arena."+table in text:
            return table+"_"+text.split()[0]
    return "other"
def observe():
    if halt.wait(.4):
        return
    known=set()
    try:
        with test.connection() as connection:
            while not halt.wait(.02):
                rows=connection.execute("SELECT pid,state,wait_event_type,wait_event,pg_blocking_pids(pid),query "
                    "FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()").fetchall()
                snapshot=[dict(pid=r[0],state=r[1],wait_type=r[2],wait=r[3],blockers=r[4],role=role(r[5])) for r in rows]
                signature=json.dumps(snapshot,sort_keys=True)
                if signature not in known and any(r["wait_type"]=="Lock" for r in snapshot):
                    known.add(signature)
                    observations.append(snapshot)
    except BaseException as error:
        report["monitor_error"]=type(error).__name__
async def exercise():
    # Earlier successful cases are unnecessary: this enters the exact reported race.
    for iteration in range(1,3):
        for key in ("concurrent_result_outcomes","concurrent_result_database","concurrent_duplicate_outcomes"):
            test.report.pop(key,None)
        began_steady,began_wall=time.monotonic(),time.time()
        item=dict(iteration=iteration)
        report["rounds"].append(item)
        try:
            details=await test.concurrent_id_and_result()
            item.update(passed=True, details=details)
        except BaseException as error:
            item.update(passed=False,error_type=type(error).__name__,error=str(error))
        item["elapsed_steady"]=time.monotonic()-began_steady
        item["elapsed_wall"]=time.time()-began_wall
        item["duplicates"]=test.report.get("concurrent_duplicate_outcomes")
        item["outcomes"]=test.report.get("concurrent_result_outcomes")
        item["database"]=test.report.get("concurrent_result_database")
        print(json.dumps(item),flush=True)
        if not item["passed"]:
            return
    report["passed"]=True
try:
    cluster.start()
    test.setup()
    cluster.sql("ALTER SYSTEM SET log_lock_waits=on; "
        "ALTER SYSTEM SET deadlock_timeout='1000ms'; SELECT pg_reload_conf();", "postgres")
    report["private_settings"]=dict(log_lock_waits=True,deadlock_timeout_ms=1000,
        production_changed=False)
    asyncio.run(exercise())
finally:
    try:
        test.stop()
        report["service_shutdowns"]=test.log
        report["pg_lock_messages"]=[line for line in cluster.log.read_text(errors="replace").splitlines()
            if any(term in line for term in ("deadlock detected","still waiting for",
                "acquired ShareLock","ShareLock on transaction","waits for","while inserting index tuple",
                "while updating tuple","while locking tuple"))
            and "STATEMENT:" not in line
            and not re.search(r"\b(SELECT|INSERT|UPDATE|DELETE)\s",line)]
        print(json.dumps(dict(pg_lock_messages=report["pg_lock_messages"])),flush=True)
        report["last_states"]=test.report.get("last_states",[])
        print(json.dumps(dict(last_states=report["last_states"])),flush=True)
        report["diagnostics"]=test.report.get("diagnostics",[])
        print(json.dumps(dict(diagnostics=report["diagnostics"])),flush=True)
    finally:
        cluster.close()
        report["cluster_cleaned"]=not cluster.root.exists()
        target=ROOT/"build/tests/storage/storage-rpc-race-repro.json"
        target.write_text(json.dumps(report,indent=2)+"\n")
sys.exit(0 if report["passed"] else 1)

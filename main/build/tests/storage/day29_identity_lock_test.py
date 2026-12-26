#!/usr/bin/env python3
"""Focused real-PG identity-lock regression, with deterministic owner barriers."""
import argparse
import json
from pathlib import Path
import sys
sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT),str(ROOT/"tests/storage")]
import psycopg
from RepositoryBoundaryTest import Acceptance, RepositoryCluster
from services.storage import application, database, repositories, transactions
args=argparse.Namespace(repository_root=ROOT,
    pg_bin=ROOT/".cache/postgresql14/root/usr/lib/postgresql/14/bin",
    pg_share=ROOT/".cache/postgresql14/root/usr/share/postgresql/14",pg_lib=None)
cluster=RepositoryCluster(args)
test=Acceptance(args,cluster,psycopg,database,transactions,repositories,application)
report=test.report
try:
    cluster.start()
    test.setup()
    test.case("result_identity_serialization_full_uint64_and_release",test.result_identity_serialization)
    if "--commit-failure" in sys.argv:
        test.case("deferred_real_commit_failure_three_cycles",test.deferred_commit_failures)
    report["passed"]=True
except BaseException as error:
    report.update(error_type=type(error).__name__,error=str(error))
finally:
    for pool in test.pools:
        pool.close()
    report["pools"]=[dict(pool.stats) for pool in test.pools]
    cluster.close()
    report["cluster_cleaned"]=not cluster.root.exists()
    (ROOT/"build/tests/storage/repository-identity-lock-report.json").write_text(json.dumps(report,indent=2)+"\n")
print(json.dumps(report,indent=2))
sys.exit(0 if report["passed"] else 1)

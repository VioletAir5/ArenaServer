#!/usr/bin/env python3
"""Reproduce Day 29 schema and query-plan evidence in one private cluster."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests" / "storage"))
sys.path.insert(0, str(ROOT))
from StorageMigrationTest import Acceptance, Cluster
from services.storage.repositories import _ACCOUNT_FIELDS, _PLAYER_FIELDS, _MATCH_FIELDS

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def nodes(plan):
    yield plan
    for child in plan.get("Plans", []):
        yield from nodes(child)

args = argparse.Namespace(repository_root=ROOT,
    pg_bin=ROOT/".cache/postgresql14/root/usr/lib/postgresql/14/bin",
    pg_share=ROOT/".cache/postgresql14/root/usr/share/postgresql/14",
    pg_lib=None, cycles=1, report=None)
target = ROOT/"build/tests/storage/day29-explain-report.json"
cluster = Cluster(args)
report = dict(schema_version=1, passed=False,
    captured_at_utc=datetime.now(timezone.utc).isoformat(),
    command=".cache/storage-venv/bin/python build/tests/storage/day29_explain.py",
    scope="Normal acceptance; private Unix-socket PostgreSQL, default planner, one measured execution per query. Not load/P99/soak evidence.",
    postgres_isolation=dict(external_dsn=False, tcp_listen=False, harness="tests/storage/StorageMigrationTest.py:Cluster"),
    source_commit_at_capture=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
    source_provenance="Working tree under final integration; final source commit pending parent handoff.",
    cleanup=dict(cluster_stopped=False, private_directory_removed=False),
    queries=[])
try:
    cluster.start()
    report["postgres_version"] = cluster.sql("SHOW server_version;").stdout.strip()
    acceptance = Acceptance(args,cluster)
    report["migration"] = acceptance.migrate("up",version=5)
    acceptance.seed()
    # Keep reference fixtures intact and add only bounded, deterministic lookup data.
    cluster.sql("""
      INSERT INTO arena.account(account_id, account_name, password_digest)
      SELECT 10000+g, 'explain_'||g,
      '$arena-pbkdf2-sha256$100000$00000000000000000000000000000000$1111111111111111111111111111111111111111111111111111111111111111'
      FROM generate_series(1,2048) g;
      INSERT INTO arena.player(player_id,account_id,display_name,mmr)
      SELECT 10000+g,10000+g,'Explain '||g,1500 FROM generate_series(1,2048) g;
      INSERT INTO arena.game_match(match_id,room_id)
      SELECT 10000+g,9223372036854775808::numeric+10000+g FROM generate_series(1,2048) g;
      INSERT INTO arena.match_player(match_id,player_id,slot,session_id,membership_epoch,initial_mmr)
      SELECT 10000+g,p,CASE p WHEN 42 THEN 1 ELSE 2 END,
        100000+2*g+CASE p WHEN 42 THEN 0 ELSE 1 END,1,1500
      FROM generate_series(1,2048) g CROSS JOIN (VALUES(42),(43)) ids(p);
      ANALYZE arena.account; ANALYZE arena.player; ANALYZE arena.game_match;
      ANALYZE arena.match_player; ANALYZE arena.settlement; ANALYZE arena.outbox;
      ANALYZE arena.runtime_ids;
    """, single=True)
    report["table_rows"] = json.loads(cluster.sql("""
      SELECT jsonb_object_agg(tablename,rows) FROM (
        SELECT 'account' tablename,count(*) rows FROM arena.account UNION ALL
        SELECT 'player',count(*) FROM arena.player UNION ALL
        SELECT 'game_match',count(*) FROM arena.game_match UNION ALL
        SELECT 'match_player',count(*) FROM arena.match_player UNION ALL
        SELECT 'settlement',count(*) FROM arena.settlement UNION ALL
        SELECT 'outbox',count(*) FROM arena.outbox UNION ALL
        SELECT 'runtime_ids',count(*) FROM arena.runtime_ids) x;
    """).stdout)
    report["schema_catalog"] = acceptance.catalog()
    catalog = report["schema_catalog"]
    report["schema_summary"] = dict(
        arena_tables=[n[0]+"."+n[1] for n in catalog["relations"] if n[0]=="arena" and n[2]=="r"],
        arena_constraints={kind:sum(1 for n in catalog["constraints"] if n[0]=="arena" and n[2]==kind)
                           for kind in ("p","f","u","c")},
        arena_indexes=sum(1 for n in catalog["indexes"] if n[0]=="arena"),
        public_migration_table="public.arena_schema_migrations")
    report["query_source_hashes"] = {
        str(path.relative_to(ROOT)):digest(path)
        for path in [ROOT/"services/storage"/file for file in
                     ("repositories.py","settlement.py","outbox.py","ids.py")]}

    report["schema_migrations"] = [
        dict(path=str(path.relative_to(ROOT)),sha256=digest(path))
        for path in sorted((ROOT/"services/storage/migrations").glob("*.sql"))]
    queries = [
      ("result_identity_guard", "services/storage/repositories.py:MatchRepository.get_for_result",
       "SELECT pg_catalog.pg_advisory_xact_lock(1001::bigint)"),
      ("account_exact_name", "services/storage/repositories.py:AccountRepository.find_by_name",
       "SELECT "+_ACCOUNT_FIELDS+" FROM arena.account WHERE account_name = 'alice'"),
      ("player_by_account", "services/storage/repositories.py:AccountRepository.find_player_by_account",
       "SELECT "+_PLAYER_FIELDS+" FROM arena.player WHERE account_id = 1"),
      ("match_parent", "services/storage/repositories.py:MatchRepository.get",
       "SELECT "+_MATCH_FIELDS+" FROM arena.game_match WHERE match_id = 1001 FOR UPDATE"),
      ("match_roster_order", "services/storage/repositories.py:MatchRepository.get",
       "SELECT player_id,slot,session_id,membership_epoch,initial_mmr,last_input_seq,final_x,final_y,last_dx,last_dy FROM arena.match_player WHERE match_id = 1001 ORDER BY slot"),
      ("settlement_receipt", "services/storage/settlement.py:SettlementRepository.get",
       "SELECT s.match_id,o.event_id FROM arena.settlement s JOIN arena.outbox o USING(settlement_id) WHERE s.settlement_id = 2001 AND s.state = 'committed'"),
      ("durable_id_lock", "services/storage/ids.py:IdRepository.reserve",
       "SELECT next_id FROM arena.runtime_ids WHERE namespace = 'match' FOR UPDATE"),
      ("durable_id_existing_max", "services/storage/ids.py:IdRepository.reserve",
       "SELECT coalesce(max(match_id),0)+1 FROM arena.game_match WHERE match_id < 9223372036854775808"),
      ("outbox_claim", "services/storage/outbox.py:OutboxRepository.claim",
       "SELECT o.event_id,o.settlement_id,o.payload,o.event_type,o.schema_version,o.attempt_count,coalesce(d.attempt_base,0) FROM arena.outbox o LEFT JOIN arena.outbox_delivery d USING(event_id) WHERE o.state = 'pending' AND o.available_at <= CURRENT_TIMESTAMP AND d.dead_at IS NULL AND (d.leased_until IS NULL OR d.leased_until <= CURRENT_TIMESTAMP) ORDER BY o.available_at,o.event_id LIMIT 10 FOR UPDATE OF o SKIP LOCKED")
    ]
    for name,source,query in queries:
        result=cluster.sql("BEGIN; EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query+"; ROLLBACK;")
        plan=json.loads(result.stdout)
        root=plan[0]
        report["queries"].append(dict(name=name, source=source, sql=query, explain=root,
          summary=dict(node_types=[p["Node Type"] for p in nodes(root["Plan"])],
            index_names=[p["Index Name"] for p in nodes(root["Plan"]) if "Index Name" in p],
            actual_rows=root["Plan"]["Actual Rows"], planning_ms=root["Planning Time"],
            execution_ms=root["Execution Time"])))
    report["advisory_locks_after"] = int(cluster.sql(
        "SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND database=(SELECT oid FROM pg_database WHERE datname=current_database());").stdout)
    assert report["advisory_locks_after"] == 0, "EXPLAIN transaction retained an advisory lock"
    report["passed"]=True
except BaseException as error:
    report["error"]=type(error).__name__+": "+str(error)
finally:
    try:
        cluster.close()
        report["cleanup"]["cluster_stopped"]=not (cluster.data/"postmaster.pid").exists()
        report["cleanup"]["private_directory_removed"]=not cluster.root.exists()
    except BaseException as error:
        report["passed"]=False
        report["cleanup"]["error"]=type(error).__name__+": "+str(error)
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
print(json.dumps(dict(passed=report["passed"],postgres_version=report.get("postgres_version"),
    query_count=len(report["queries"]),cleanup=report["cleanup"],
    error=report.get("error"),plans=[dict(name=q["name"],**q["summary"]) for q in report["queries"]]),indent=2))
sys.exit(0 if report["passed"] else 1)

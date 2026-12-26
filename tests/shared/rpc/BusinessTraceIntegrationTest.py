#!/usr/bin/env python3
"""Actual Gateway/Lobby components to StorageService/Worker/private PostgreSQL.

Auth is a documented collaborator fixture. Gateway's public transport is memory;
its production dispatcher/routes and both internal RPC network hops are real.
"""
import argparse
import asyncio
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import time


def identity(pid):
    try:
        status = Path(f"/proc/{pid}/status").read_text()
        if next(v.split()[1] for v in status.splitlines() if v.startswith("Tgid:")) != str(pid):
            return None
        tail = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return dict(pid=pid, pgid=int(tail[2]), starttoken=tail[19])
    except (FileNotFoundError, ProcessLookupError, StopIteration):
        return None


async def check(args, cluster):
    from shared.runtime.protocol import Protocol
    from shared.runtime.rpc import Server
    from shared.runtime import structured_log as log
    from services.storage.database import Database
    from services.storage.server import StorageService
    from RpcDiagnosticsTest import strict_record
    protocol = Protocol(args.descriptor)
    db = Database(kwargs=dict(host=str(cluster.socket), port=5432,
        dbname="arena_rpc_trace", user="arena_test", connect_timeout=1,
        password="DSN_PASSWORD_CANARY_TRACE37"), min_size=0, max_size=4)
    service = StorageService(protocol, db, max_workers=2)
    chunks = []
    def write(data):
        chunks.append(bytes(data))
        return log.WriteResult(len(data), log.WriteState.Progress)
    logger = log.StructuredLog(log.Config(log.Service.Storage, 256, 1), write)
    server = Server(protocol, service.handlers, service="storage",
        caller_tokens={"lobby": "s"*48}, diagnostics=logger)
    process = None
    owned = None
    signals = []
    report = dict(passed=False, scope=__doc__, forced=False, signals=signals)
    try:
        port = await server.start()
        service.start()
        native = args.out / "native"
        native.mkdir()
        process = await asyncio.create_subprocess_exec(str(args.probe), str(port),
            str(args.out / "work"), str(native), cwd=args.repository_root,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, start_new_session=True)
        owned = identity(process.pid)
        if owned is None or owned["pgid"] != process.pid:
            raise AssertionError("owned probe identity unavailable")
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), 90)
        except asyncio.TimeoutError:
            current = identity(process.pid)
            if current == owned:
                os.killpg(owned["pgid"], signal.SIGTERM)
                signals.append("SIGTERM:owned-timeout")
                report["forced"] = True
            try:
                stdout, stderr = await asyncio.wait_for(process.communicate(), 5)
            except asyncio.TimeoutError:
                report["residual_identity"] = identity(process.pid)
                raise AssertionError("owned probe did not stop after bounded TERM") from None
            raise AssertionError("owned probe timeout; no retry")
        finally:
            report["owned_identity"] = owned
            report["owned_identity_after"] = identity(process.pid)
        (args.out / "probe.stdout").write_bytes(stdout)
        (args.out / "probe.stderr").write_bytes(stderr)
        report["probe_returncode"] = process.returncode
        if process.returncode != 0 or report["owned_identity_after"] is not None:
            raise AssertionError("actual business probe failed or retained process")
        probe = json.loads((native / "probe.json").read_text())
        if not probe["passed"] or not probe["physical_closed"]:
            raise AssertionError("actual component closure missing")
        roots = probe["roots"]
        if len(roots) != 2 or roots[0] == roots[1] or probe["client_request_id"] != 17:
            raise AssertionError("repeated client ID did not receive two roots")
        for root in roots:
            log.read_trace_id(root)
        if len(probe["committed_revisions"]) != 2 or any(v <= 0 for v in probe["committed_revisions"]):
            raise AssertionError("real login WAL commit revisions missing")
        await server.close(grace=1)
        await service.close()
        logger.drain(4096)
        stats = logger.stats()
        if stats.pending or stats.dropped or stats.suppressed:
            raise AssertionError("fixture sampleEvery1 lost records")
        storage_path = args.out / "storage.ndjson"
        storage_path.write_bytes(b"".join(chunks))
        paths = [native / "gateway.ndjson", native / "lobby.ndjson", storage_path]
        records = []
        for path in paths:
            data = path.read_bytes()
            if len(data) > 2*1024*1024:
                raise AssertionError("fixture diagnostic artifact bound exceeded")
            for canary in (b"PASSWORD_CANARY_TRACE37", b"TOKEN_CANARY_TRACE37",
                           b"DSN_PASSWORD_CANARY_TRACE37", b"postgresql://"):
                if canary in data:
                    raise AssertionError("credential canary in typed diagnostics")
            records.extend(strict_record(line) for line in data.splitlines())
        per_root = []
        for root in roots:
            selected = [row for row in records if row["trace_id"] == root]
            if Counter(row["service"] for row in selected) != {"gateway": 1, "lobby": 2, "storage": 1}:
                raise AssertionError("actual business root did not cross both RPC hops")
            if any(row["error_code"] != 0 or row["event"] != "rpc_result" for row in selected):
                raise AssertionError("selected RPC result disagrees with successful durable login")
            gateway = next(row for row in selected if row["service"] == "gateway")
            storage = next(row for row in selected if row["service"] == "storage")
            lobby_hops = Counter(row["rpc_request_id"] for row in selected if row["service"] == "lobby")
            if lobby_hops != Counter([gateway["rpc_request_id"], storage["rpc_request_id"]]):
                raise AssertionError("wire hop identity mismatched across real endpoints")
            per_root.append(dict(trace=root, root_request_id=gateway["request_id"],
                gateway_hop=gateway["rpc_request_id"], storage_hop=storage["rpc_request_id"],
                final_rpc_statuses=[row["error_code"] for row in selected]))
        if server.inflight or service.worker.stats["active"] or db.stats["checked_out"] or not db.stats["closed"]:
            raise AssertionError("Storage physical workers/pool did not close")
        report.update(passed=True, roots=per_root, probe=probe,
            storage_worker=service.worker.stats, storage_pool=db.stats,
            raw_files={str(path):dict(bytes=path.stat().st_size,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest()) for path in paths},
            record_count=len(records), sampling_scope="fixture sampleEvery1 only; not production log coverage99.9%",
            gaps=["Auth collaborator is not production signer", "Gateway public transport is memory",
                  "No production apps FD bootstrap/sink adapter/key provisioning integration", "No performance/SLO claim"])
        return report
    finally:
        if process is not None and process.returncode is None:
            current = identity(process.pid)
            if current == owned:
                os.killpg(owned["pgid"], signal.SIGTERM)
                signals.append("SIGTERM:owned-cleanup")
                report["forced"] = True
            try:
                await asyncio.wait_for(process.wait(), 5)
            except asyncio.TimeoutError:
                report["residual_identity"] = identity(process.pid)
        await server.close(grace=1)
        await service.close()
        db.close()
        (args.out / "lifecycle.json").write_text(json.dumps(report, indent=2)+"\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument("--descriptor", type=Path, required=True)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--pg-share", type=Path)
    parser.add_argument("--pg-lib", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    sys.path[:0] = [str(args.repository_root), str(args.repository_root / "tests/storage"),
                    str(args.repository_root / "tests/shared/rpc")]
    sys.dont_write_bytecode = True
    from StorageMigrationTest import Cluster, run
    cluster = Cluster(args)
    report = dict(passed=False)
    try:
        cluster.start()
        cluster.create("arena_rpc_trace")
        migration = run([sys.executable, args.repository_root / "services/storage/migrate.py", "up"],
                        cluster.environment("arena_rpc_trace"), timeout=95)
        (args.out / "migration.stdout").write_text(migration.stdout)
        (args.out / "migration.stderr").write_text(migration.stderr)
        if migration.returncode:
            raise AssertionError("private trace database migration failed")
        cluster.sql((args.repository_root / "services/storage/fixtures/seed.sql").read_text(),
                    "arena_rpc_trace", single=True)
        report = asyncio.run(check(args, cluster))
    except Exception as error:
        report.update(passed=False, error_type=type(error).__name__)
    finally:
        cluster.close()
        report["private_pg_closed"] = not (cluster.data / "postmaster.pid").exists()
        (args.out / "report.json").write_text(json.dumps(report, indent=2)+"\n")
    return 0 if report.get("passed") and report.get("private_pg_closed") else 1

if __name__ == "__main__":
    raise SystemExit(main())

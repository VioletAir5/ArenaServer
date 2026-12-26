#!/usr/bin/env python3
"""Real Gateway/Lobby components to StorageService/Worker/private PostgreSQL.

Gateway and Lobby share one C++ host; Storage runs in this Python process.
Auth is an explicit collaborator. Public Gateway transport and log sinks are
memory fixtures. Both internal RPC TCP hops and the private database are real.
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


OUTPUT_LIMIT = 4 * 1024 * 1024
CANARIES = (b"PASSWORD_CANARY_TRACE37", b"TOKEN_CANARY_TRACE37",
            b"DSN_PASSWORD_CANARY_TRACE37", b"postgresql://")


def require(value, label):
    if not value:
        raise AssertionError(label)


def identity(pid):
    try:
        status = Path(f"/proc/{pid}/status").read_text()
        if next(v.split()[1] for v in status.splitlines() if v.startswith("Tgid:")) != str(pid):
            return None
        tail = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return dict(pid=pid, pgid=int(tail[2]), ppid=int(tail[1]), starttoken=tail[19])
    except (FileNotFoundError, ProcessLookupError, StopIteration):
        return None


def same_birth(saved):
    current = identity(saved["pid"]) if saved else None
    return current is not None and current["starttoken"] == saved["starttoken"]


def group_members(pgid):
    return [item for path in Path("/proc").iterdir() if path.name.isdecimal()
            for item in [identity(int(path.name))] if item and item["pgid"] == pgid]


def pg_children(parent):
    identities = [item for path in Path("/proc").iterdir() if path.name.isdecimal()
                  for item in [identity(int(path.name))] if item]
    selected = {parent["pid"]: parent}
    while True:
        new = {item["pid"]: item for item in identities if item["ppid"] in selected}
        if all(pid in selected for pid in new):
            return list(selected.values())
        selected.update(new)


async def capture(reader, path):
    """Always drain pipes; preserve a bounded prefix and report truncation."""
    total = 0
    with path.open("wb") as out:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            remaining = max(0, OUTPUT_LIMIT - total)
            out.write(data[:remaining])
            total += len(data)
    return dict(total_bytes=total, saved_bytes=min(total, OUTPUT_LIMIT),
                truncated=total > OUTPUT_LIMIT)


def scan(path):
    raw = path.read_bytes()
    require(len(raw) <= OUTPUT_LIMIT, "diagnostic artifact size bound")
    require(not any(value in raw for value in CANARIES), "sensitive canary in diagnostics")
    return dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())


async def check(args, cluster):
    from shared.runtime.protocol import Protocol
    from shared.runtime.rpc import Server, RpcError
    from shared.runtime import structured_log as log
    from services.storage.database import Database
    from services.storage.server import StorageService
    from RpcDiagnosticsTest import strict_record

    protocol = Protocol(args.descriptor)
    chunks, metadata = [], []
    service = server = None
    process = owned = None
    readers = []
    drain_task = None
    report = dict(passed=False, scope=__doc__, python_storage_pid=os.getpid(),
                  forced=False, signals=[], storage_metadata=metadata)
    lifecycle = args.out / "lifecycle.json"
    db = Database(kwargs=dict(host=str(cluster.socket), port=5432,
        dbname="arena_rpc_trace", user="arena_test", connect_timeout=1,
        password="DSN_PASSWORD_CANARY_TRACE37"), min_size=0, max_size=4)
    try:
        service = StorageService(protocol, db, max_workers=2)

        def write(data):
            require(sum(map(len, chunks)) + len(data) <= 2 * 1024 * 1024,
                    "Storage diagnostic buffer bound")
            chunks.append(bytes(data))
            return log.WriteResult(len(data), log.WriteState.Progress)

        logger = log.StructuredLog(log.Config(log.Service.Storage, 256, 1), write)
        # Observe the real public handler boundary without replacing its business
        # implementation, payload, Context, response, repository, or Worker.
        handlers = dict(service.handlers)
        actual_player = handlers["player.get"]

        async def observed_player(payload, context):
            trace = log.read_trace_id(context.correlation_id)
            require(context.service_path == ("gateway", "lobby", "storage"),
                    "Storage validated parent path")
            row = dict(trace_id=trace.view(), root_request_id=trace.request_id(),
                       rpc_request_id=context.request_id,
                       service_path=list(context.service_path), selected_status=None)
            metadata.append(row)
            try:
                result = await actual_player(payload, context)
            except RpcError as error:
                row["selected_status"] = error.status
                raise
            reply = protocol.message("arena.storage.PlayerGetReply").FromString(result)
            request = protocol.message("arena.storage.PlayerGetRequest").FromString(payload)
            require(reply.player.player_id == request.player_id and request.player_id in (42, 43),
                    "real repository player result")
            row["repository_identity_matched"] = True
            row["selected_status"] = 0
            return result

        handlers["player.get"] = observed_player
        server = Server(protocol, handlers, service="storage",
            caller_tokens={"lobby": "s" * 48}, diagnostics=logger)
        port = await server.start()
        service.start()

        async def drain_diagnostics():
            while True:
                logger.drain(64)
                await asyncio.sleep(.01)

        drain_task = asyncio.create_task(drain_diagnostics())
        native = args.out / "native"
        native.mkdir()
        process = await asyncio.create_subprocess_exec(str(args.probe), str(port),
            str(args.out / "work"), str(native), cwd=args.repository_root,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, start_new_session=True)
        owned = identity(process.pid)
        require(owned is not None and owned["pgid"] == process.pid,
                "owned native identity unavailable")
        readers = [asyncio.create_task(capture(process.stdout, args.out / "probe.stdout")),
                   asyncio.create_task(capture(process.stderr, args.out / "probe.stderr"))]
        try:
            await asyncio.wait_for(process.wait(), 90)
        except asyncio.TimeoutError:
            raise AssertionError("owned native ninety-second guard expired") from None
        streams = await asyncio.wait_for(asyncio.gather(*readers), 5)
        report.update(probe_returncode=process.returncode, capture=streams,
                      owned_identity=owned, owned_identity_after=identity(process.pid),
                      owned_group_after=group_members(owned["pgid"]))
        require(process.returncode == 0 and not same_birth(owned)
                and not report["owned_group_after"], "actual business probe failure or residual")
        require(not any(item["truncated"] for item in streams), "native output truncated")
        probe = json.loads((native / "probe.json").read_text())
        require(probe["passed"] and probe["physical_closed"], "component physical closure")
        require(probe["native_pid"] == owned["pid"] != os.getpid(), "cross-process identity")
        roots = probe["roots"]
        require(len(roots) == 2 and roots[0] != roots[1]
                and probe["client_request_id"] == 17, "two roots for repeated client ID")
        for root in roots:
            log.read_trace_id(root)
        revisions = probe["committed_revisions"]
        require(len(revisions) == 2 and 0 < revisions[0] < revisions[1]
                and probe["authority_commits_at_login"] > 0, "actual ordered login WAL commits")
        require(probe["selected_rpc_statuses"] == [0, 0], "actual Lobby selected statuses")
        require(len(metadata) == 2 and [row["trace_id"] for row in metadata] == roots
                and all(row["selected_status"] == 0 for row in metadata),
                "actual transport metadata root continuity")
        require(server.method_calls["player.get"] == server.method_completed["player.get"] == 2,
                "two actual Storage player calls completed")
        await server.close(grace=1)
        await service.close()
        logger.drain(4096)
        stats = logger.stats()
        require(not (stats.pending or stats.dropped or stats.suppressed or stats.counter_overflow)
                and stats.healthy, "Storage sampleEvery1 diagnostic completeness")
        storage_path = args.out / "storage.ndjson"
        storage_path.write_bytes(b"".join(chunks))
        paths = [native / "gateway.ndjson", native / "lobby.ndjson", storage_path]
        records = [strict_record(line) for path in paths for line in path.read_bytes().splitlines()]
        per_root = []
        for index, root in enumerate(roots):
            selected = [row for row in records if row["trace_id"] == root]
            require(Counter(row["service"] for row in selected)
                    == {"gateway": 1, "lobby": 2, "storage": 1}, "four actual terminal hop records")
            require(all(row["error_code"] == 0 and row["event"] == "rpc_result" for row in selected),
                    "selected terminal statuses disagree with successful durable login")
            gateway = next(row for row in selected if row["service"] == "gateway")
            storage = next(row for row in selected if row["service"] == "storage")
            require(gateway["rpc_request_id"] == probe["lobby_hops"][index]
                    and storage["rpc_request_id"] == metadata[index]["rpc_request_id"],
                    "actual wire hop IDs agree with independent handler metadata")
            require(Counter(row["rpc_request_id"] for row in selected if row["service"] == "lobby")
                    == Counter([gateway["rpc_request_id"], storage["rpc_request_id"]]),
                    "client and server physical hop identity")
            require(all(row["request_id"] == metadata[index]["root_request_id"] for row in selected),
                    "root request identity distinct from per-hop/client identity")
            per_root.append(dict(trace_id=root, root_request_id=gateway["request_id"],
                gateway_hop=gateway["rpc_request_id"], storage_hop=storage["rpc_request_id"],
                selected_rpc_statuses=[row["error_code"] for row in selected]))
        require(not server.inflight and not service.worker.stats["active"]
                and service.worker.stats["closed"] and not db.stats["checked_out"]
                and db.stats["closed"], "Storage physical drain")
        diagnostic_paths = paths + [args.out / "probe.stdout", args.out / "probe.stderr"]
        report.update(passed=True, roots=per_root, probe=probe,
            storage_worker=service.worker.stats, storage_pool=db.stats,
            raw_files={str(path): scan(path) for path in diagnostic_paths},
            parsed_log_records=len(records), fixture_root_count=2,
            propagated_metadata_roots=2, fixture_metadata_continuity=1.0,
            sampling_scope="sampleEvery1 fixture; metadata continuity is independent of sampled log coverage",
            gaps=["Two C++ roles share one process; no production Gateway/Lobby executable bootstrap",
                  "Auth collaborator is not production signer; public transport is memory",
                  "No player-hash attachment to RPC events yet; optional player_hash remains null",
                  "No SocketSink/app FD bootstrap/key provisioning integration",
                  "No hundred-thousand-errors/s injection or production trace coverage/SLO claim"])
        return report
    finally:
        try:
            if process is not None and process.returncode is None:
                current = identity(process.pid)
                if (owned and current and current["starttoken"] == owned["starttoken"]
                        and current["pgid"] == owned["pgid"]):
                    try:
                        os.killpg(owned["pgid"], signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    else:
                        report["signals"].append("SIGTERM:owned-native-cleanup")
                        report["forced"] = True
                try:
                    await asyncio.wait_for(process.wait(), 5)
                except asyncio.TimeoutError:
                    report["residual_identity"] = identity(process.pid)
            if drain_task is not None:
                drain_task.cancel()
                await asyncio.gather(drain_task, return_exceptions=True)
            if readers:
                try:
                    report["capture_final"] = await asyncio.wait_for(asyncio.gather(*readers), 5)
                except asyncio.TimeoutError:
                    report["capture_drain_incomplete"] = True
                    for reader in readers:
                        reader.cancel()
                    await asyncio.gather(*readers, return_exceptions=True)
            report["owned_identity"] = owned
            report["owned_identity_after"] = identity(owned["pid"]) if owned else None
            report["owned_group_after"] = group_members(owned["pgid"]) if owned else []
        finally:
            try:
                if server is not None:
                    await server.close(grace=1)
            finally:
                try:
                    if service is not None:
                        await service.close()
                finally:
                    try:
                        # A constructor failure may leave no Service to own this pool.
                        # Pool close is idempotent after the normal Service drain.
                        await asyncio.to_thread(db.close)
                    finally:
                        lifecycle.write_text(json.dumps(report, indent=2) + "\n")



def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument("--descriptor", type=Path, required=True)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--pg-share", type=Path)
    parser.add_argument("--pg-lib", type=Path)
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--out", type=Path)
    destination.add_argument("--out-root", type=Path)
    args = parser.parse_args()
    if args.out_root:
        args.out = args.out_root / f"business-{time.time_ns()}-{os.getpid()}"
    args.out.mkdir(parents=True, exist_ok=False)
    sys.path[:0] = [str(args.repository_root), str(args.repository_root / "tests/storage"),
                    str(args.repository_root / "tests/shared/rpc")]
    sys.dont_write_bytecode = True
    from StorageMigrationTest import Cluster, run
    cluster = Cluster(args)
    report = dict(passed=False, status="NOT_STARTED")
    pg_owned = []
    try:
        cluster.start()
        pg_pid = int((cluster.data / "postmaster.pid").read_text().splitlines()[0])
        pg_identity = identity(pg_pid)
        require(pg_identity is not None, "owned postmaster identity")
        pg_owned = pg_children(pg_identity)
        cluster.create("arena_rpc_trace")
        migration = run([sys.executable, args.repository_root / "services/storage/migrate.py", "up"],
                        cluster.environment("arena_rpc_trace"), timeout=95)
        (args.out / "migration.stdout").write_text(migration.stdout[:OUTPUT_LIMIT])
        (args.out / "migration.stderr").write_text(migration.stderr[:OUTPUT_LIMIT])
        require(len(migration.stdout) <= OUTPUT_LIMIT and len(migration.stderr) <= OUTPUT_LIMIT,
                "migration diagnostic bound")
        require(migration.returncode == 0, "private database migration")
        cluster.sql((args.repository_root / "services/storage/fixtures/seed.sql").read_text(),
                    "arena_rpc_trace", single=True)
        resources_before = dict(fd=len(tuple(Path("/proc/self/fd").iterdir())),
                                threads=len(tuple(Path("/proc/self/task").iterdir())))
        report = asyncio.run(check(args, cluster))
        resources_after = dict(fd=len(tuple(Path("/proc/self/fd").iterdir())),
                               threads=len(tuple(Path("/proc/self/task").iterdir())))
        report.update(python_resources_before=resources_before, python_resources_after=resources_after)
        require(resources_before == resources_after, "Python loop/pool descriptor and thread return")
    except Exception as error:
        lifecycle = args.out / "lifecycle.json"
        if lifecycle.exists():
            report = json.loads(lifecycle.read_text())
        report.update(passed=False, error_type=type(error).__name__)
        if isinstance(error, AssertionError):
            report["failure_stage"] = str(error)
    finally:
        # Ordinary fast PG shutdown only. No immediate mode, fault injection,
        # SIGKILL, or operation against an external database is permitted here.
        postmaster_file = cluster.data / "postmaster.pid"
        try:
            if postmaster_file.exists():
                current_pid = int(postmaster_file.read_text().splitlines()[0])
                current = identity(current_pid)
                if current and any(item["pid"] == current_pid and item["starttoken"] == current["starttoken"]
                                   for item in pg_owned):
                    pg_owned = pg_children(current)
                    stopped = run([cluster.tool("pg_ctl"), "-D", cluster.data,
                                   "-m", "fast", "-w", "-t", "15", "stop"], cluster.base, timeout=20)
                    report["pg_stop_returncode"] = stopped.returncode
                else:
                    report["pg_stop_identity_gap"] = True
        except Exception as error:
            report["pg_stop_error_type"] = type(error).__name__
        residual = [item for item in pg_owned if same_birth(item)]
        report.update(owned_pg_identities=pg_owned, residual_pg_identities=residual,
                      private_pg_closed=not postmaster_file.exists() and not residual)
        if report["private_pg_closed"]:
            cluster.tmp.cleanup()
        else:
            # Preserve the owned path for Root cleanup; do not recursively remove
            # a data directory beneath a process that might still be running.
            cluster.tmp._finalizer.detach()
            report["residual_pg_directory"] = str(cluster.root)
        for name in ("migration.stdout", "migration.stderr"):
            path = args.out / name
            if path.exists():
                try:
                    scan(path)
                except AssertionError:
                    report.update(passed=False, sensitive_scan_failed=True)
        report["passed"] = bool(report.get("passed") and report["private_pg_closed"]
                                and not report.get("forced"))
        (args.out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

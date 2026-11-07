#!/usr/bin/env python3
"""Strict trace/schema oracles and real loopback RPC component diagnostics."""
import argparse
import asyncio
from collections import Counter
import concurrent.futures
import json
import os
from pathlib import Path
import re
import sys
import time
import unittest
import xml.etree.ElementTree as ET

M = RPC = PROTOCOL = CPP_XML = None
FIELDS = {"schema_version", "service", "event", "operation", "request_id",
          "rpc_request_id", "trace_id", "player_hash", "error_code", "error_name",
          "severity", "retryability", "retryable", "timestamp_unix_ms", "duration_ns"}
NAMES = ("OK", "INVALID_ARGUMENT", "NOT_FOUND", "UNAVAILABLE", "OVERLOADED",
         "DEADLINE_EXCEEDED", "CANCELLED", "CONFLICT", "INTERNAL", "OUTCOME_UNKNOWN",
         "UNAUTHENTICATED", "INCOMPATIBLE_VERSION", "CALL_CYCLE")


def strict_record(line):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise AssertionError("duplicate diagnostic field")
            result[key] = value
        return result
    value = json.loads(line, object_pairs_hook=pairs,
                       parse_constant=lambda _: (_ for _ in ()).throw(AssertionError("nonfinite")))
    assert set(value) == FIELDS, set(value)
    assert type(value["schema_version"]) is int and value["schema_version"] == 1
    assert value["service"] in {"gateway", "lobby", "room", "storage", "auth", "match"}
    assert value["event"] == "rpc_result"
    assert value["operation"] == "rpc" and value["player_hash"] is None
    trace = value["trace_id"]
    assert type(trace) is str and re.fullmatch(r"trace-[0-9a-f]{16}-[0-9a-f]{16}-[0-9a-f]{16}", trace)
    assert int(trace[6:39].replace("-", ""), 16) != 0
    for name in ("request_id", "rpc_request_id", "timestamp_unix_ms", "duration_ns", "error_code"):
        assert type(value[name]) is int and 0 <= value[name] < 1 << 64
    assert value["request_id"] == int(trace[40:56], 16) != 0
    code = value["error_code"]
    assert 0 <= code < 13 and value["error_name"] == NAMES[code]
    assert value["severity"] == ("critical" if code == 9 else "error" if code in (8, 11, 12)
                                  else "info" if code in (0, 2, 6) else "warning")
    never = code in (0, 9, 11, 12)
    assert value["retryability"] == ("never" if never else "explicit_only")
    assert type(value["retryable"]) is bool and not (never and value["retryable"])
    return value


class TraceContract(unittest.TestCase):
    def test_strict_reader_roundtrips_only_canonical_bounded_traces(self):
        for high, low, root in ((1, 0, 1), (0, 1, 42), ((1 << 64)-1, (1 << 64)-1, (1 << 64)-1)):
            trace = M.make_trace_id(high, low, root)
            self.assertEqual(M.read_trace_id(trace.view()).view(), trace.view())
            self.assertEqual(M.read_trace_id(trace.view()).request_id(), root)
        good = M.make_trace_id(1, 2, 3).view()
        for bad in (None, b"trace", "", good.upper(), good+"x", good[:-1],
                    "trace-"+"0"*16+"-"+"0"*16+"-"+"1"*16,
                    good[:40]+"0"*16, good.replace("-", "_", 1), "TOKEN_CANARY_TRACE", "界"*56):
            with self.assertRaises(M.LogError):
                M.read_trace_id(bad)
        for args in ((0, 0), (True, 1), (1, None), (-1, 0), (1 << 64, 0)):
            with self.assertRaises(M.LogError):
                M.TraceSource(*args)

    def test_independent_roots_and_legacy_discontinuities(self):
        source = M.TraceSource(7, 8)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
            traces = list(workers.map(lambda _: source.next(), range(256)))
        self.assertEqual(sorted(t.request_id() for t in traces), list(range(1, 257)))
        self.assertEqual(len({t.view() for t in traces}), 256)
        external = M.make_trace_id(9, 10, 10001)
        self.assertEqual(source.select(external.view()).view(), external.view())
        self.assertEqual(source.discontinuities, 0)
        self.assertEqual(source.select("", parent_expected=False).request_id(), 257)
        self.assertEqual(source.discontinuities, 0)
        self.assertEqual(source.select("").request_id(), 258)
        self.assertEqual(source.discontinuities, 1)
        self.assertEqual(source.select("legacy-correlation").request_id(), 259)
        self.assertEqual(source.select("TOKEN_CANARY_TRACE").request_id(), 260)
        self.assertEqual(source.discontinuities, 3)
        self.assertEqual(source.exhaustions, 0)
        self.assertIs(M.process_trace_source(), M.process_trace_source())

    def test_actual_cpp_rpc_witnesses_have_safe_schema_and_once_results(self):
        tree = ET.parse(CPP_XML)
        cases = tree.findall(".//testcase")
        self.assertTrue(cases)
        self.assertFalse(tree.findall(".//failure") + tree.findall(".//error") + tree.findall(".//skipped"))
        records = []
        for prop in tree.findall(".//property"):
            if prop.attrib.get("name", "").endswith("_ndjson_hex"):
                records.extend(strict_record(line) for line in bytes.fromhex(prop.attrib["value"]).splitlines())
        self.assertGreaterEqual(len(records), 4)
        terminals = Counter((v["service"], v["trace_id"], v["rpc_request_id"]) for v in records)
        self.assertTrue(all(count == 1 for count in terminals.values()))


class PythonRpcDiagnostics(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.servers = []
        self.baseline_fds = len(os.listdir("/proc/self/fd"))
        self.logs = []

    async def asyncTearDown(self):
        for server in reversed(self.servers):
            await server.close(grace=.05)
            self.assertEqual(server.inflight, 0)
            self.assertFalse(server._writers)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertEqual(len(os.listdir("/proc/self/fd")), self.baseline_fds)

    def logger(self, service, capacity=64, failed=False):
        parts = []
        def write(data):
            if failed:
                return M.WriteResult(0, M.WriteState.Failed)
            parts.append(bytes(data))
            return M.WriteResult(len(data), M.WriteState.Progress)
        logger = M.StructuredLog(M.Config(service, capacity, 1), write)
        self.logs.append((logger, parts))
        return logger

    async def server(self, handlers, **kwargs):
        server = RPC.Server(PROTOCOL, handlers, **kwargs)
        self.servers.append(server)
        return server, await server.start()

    def records(self):
        result = []
        for logger, parts in self.logs:
            logger.drain(4096)
            stats = logger.stats()
            self.assertEqual(stats.seen, stats.emitted+stats.suppressed+stats.dropped+stats.pending)
            self.assertFalse(stats.counter_overflow)
            result.extend(strict_record(line) for line in b"".join(parts).splitlines())
        return result

    async def test_authenticated_chain_preserves_root_hop_and_parent_deadline(self):
        gateway = self.logger(M.Service.Gateway)
        lobby = self.logger(M.Service.Lobby)
        storage = self.logger(M.Service.Storage)
        observed = []
        async def echo(payload, context):
            observed.append(context)
            return payload
        _, storage_port = await self.server({"echo": echo}, service="storage",
            caller_tokens={"lobby": "S"*48}, diagnostics=storage)
        child = RPC.Client(PROTOCOL, "127.0.0.1", storage_port, service_token="S"*48,
            caller_service="lobby", target_service="storage", diagnostics=lobby)
        # A genuine prior hop makes the child's next wire ID differ from ingress.
        await child.call("echo", b"warm", correlation_id=M.make_trace_id(1, 2, 41).view())
        async def forward(payload, context):
            return await child.call("echo", payload, context=context, timeout=2)
        _, lobby_port = await self.server({"forward": forward}, service="lobby",
            caller_tokens={"gateway": "G"*48}, diagnostics=lobby)
        client = RPC.Client(PROTOCOL, "127.0.0.1", lobby_port, service_token="G"*48,
            caller_service="gateway", target_service="lobby", diagnostics=gateway)
        source = M.TraceSource(3, 4)
        for _ in range(43):
            trace = source.next()
        parent = RPC.Context(9000, trace.view(), time.monotonic()+1, "idempotency-canary", ("gateway",))
        secret = b"TOKEN_CANARY password=secret postgresql://user:pw@host/db raw_player_123456"
        self.assertEqual(await client.call("forward", secret, context=parent), secret)
        self.assertEqual(observed[-1].correlation_id, trace.view())
        self.assertEqual(observed[-1].service_path, ("gateway", "lobby", "storage"))
        self.assertLessEqual(observed[-1].deadline, parent.deadline+.005)
        rows = [v for v in self.records() if v["trace_id"] == trace.view()]
        self.assertEqual(len(rows), 4)
        self.assertEqual({v["request_id"] for v in rows}, {43})
        self.assertEqual({v["rpc_request_id"] for v in rows}, {1, 2})
        self.assertNotIn("TOKEN_CANARY", json.dumps(rows))
        self.assertNotIn("postgresql", json.dumps(rows))
        self.assertNotIn("idempotency-canary", json.dumps(rows))
        self.assertEqual(client.inflight+child.inflight, 0)

    async def test_legacy_correlation_preserves_business_value_but_has_local_roots(self):
        logger = self.logger(M.Service.Lobby)
        observed = []
        async def echo(payload, context):
            observed.append(context.correlation_id)
            return payload
        _, port = await self.server({"echo": echo}, diagnostics=logger)
        client = RPC.Client(PROTOCOL, "127.0.0.1", port, diagnostics=logger)
        before = M.process_trace_source().discontinuities
        self.assertEqual(await client.call("echo", b"legacy", correlation_id="legacy_CANARY_37"), b"legacy")
        rows = self.records()
        self.assertEqual(observed, ["legacy_CANARY_37"])
        self.assertEqual(M.process_trace_source().discontinuities, before+2)
        self.assertEqual(len({v["trace_id"] for v in rows}), 2)
        self.assertNotIn("legacy_CANARY_37", json.dumps(rows))
        self.assertEqual(len(rows), 2)
        self.assertEqual(await client.call("echo", b"fresh"), b"fresh")
        fresh_trace = M.read_trace_id(observed[-1])
        self.assertEqual(M.process_trace_source().discontinuities, before+2)
        fresh_rows = [v for v in self.records() if v["trace_id"] == fresh_trace.view()]
        self.assertEqual(len(fresh_rows), 2)
        self.assertEqual({v["event"] for v in fresh_rows}, {"rpc_result"})

    async def test_outcome_unknown_is_not_retried_and_never_logs_retryable_true(self):
        logger = self.logger(M.Service.Storage)
        calls = 0
        async def reject(payload, context):
            nonlocal calls
            calls += 1
            raise RPC.RpcError(RPC.OUTCOME_UNKNOWN, retryable=True)
        _, port = await self.server({"mutate": reject}, diagnostics=logger)
        client = RPC.Client(PROTOCOL, "127.0.0.1", port, diagnostics=logger)
        with self.assertRaises(RPC.RpcError) as caught:
            await client.call("mutate", b"TOKEN_CANARY", correlation_id=M.make_trace_id(1, 2, 44).view())
        self.assertEqual(caught.exception.status, RPC.OUTCOME_UNKNOWN)
        self.assertFalse(caught.exception.retryable)
        self.assertEqual(calls, 1)
        result = [v for v in self.records() if v["event"] == "rpc_result"]
        self.assertEqual(len(result), 2)
        self.assertTrue(all(v["error_code"] == 9 and not v["retryable"] for v in result))

    async def test_local_capacity_and_cancellation_finish_once_and_drain_loans(self):
        logger = self.logger(M.Service.Gateway)
        entered, cleaned = asyncio.Event(), asyncio.Event()
        async def wait(payload, context):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()
        server, port = await self.server({"wait": wait}, diagnostics=logger)
        client = RPC.Client(PROTOCOL, "127.0.0.1", port, max_inflight=1, diagnostics=logger)
        first = asyncio.create_task(client.call("wait", correlation_id=M.make_trace_id(1, 2, 45).view()))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            with self.assertRaises(RPC.RpcError) as caught:
                await client.call("wait", correlation_id=M.make_trace_id(1, 2, 46).view())
            self.assertEqual(caught.exception.status, RPC.OVERLOADED)
        finally:
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
        await asyncio.wait_for(cleaned.wait(), 2)
        await server.close(grace=.05)
        self.assertEqual(client.inflight, 0)
        rows = self.records()
        self.assertEqual(sum(v["event"] == "rpc_result" and v["error_code"] == 4 for v in rows), 1)
        self.assertEqual(sum(v["event"] == "rpc_result" and v["error_code"] == 6 for v in rows), 2)
        self.assertEqual(len(rows), 3)

    async def test_auth_and_local_cycle_reject_before_business_without_secret_fields(self):
        logger = self.logger(M.Service.Lobby)
        calls = 0
        async def echo(payload, context):
            nonlocal calls
            calls += 1
            return payload
        server, port = await self.server({"echo": echo}, service="storage",
            caller_tokens={"lobby": "T"*48}, diagnostics=logger)
        client = RPC.Client(PROTOCOL, "127.0.0.1", port, service_token="WRONG_TOKEN_CANARY_37"*2,
            caller_service="lobby", target_service="storage", diagnostics=logger)
        with self.assertRaises(RPC.RpcError) as caught:
            await client.call("echo", correlation_id=M.make_trace_id(1, 2, 47).view())
        self.assertEqual(caught.exception.status, RPC.UNAUTHENTICATED)
        before = server.accepted
        cycle = RPC.Context(100, M.make_trace_id(1, 2, 48).view(), time.monotonic()+1, "", ("storage", "lobby"))
        with self.assertRaises(RPC.RpcError) as caught:
            await client.call("echo", context=cycle)
        self.assertEqual(caught.exception.status, RPC.CALL_CYCLE)
        self.assertEqual(server.accepted, before)
        self.assertEqual(calls, 0)
        rows = self.records()
        self.assertEqual(sum(v["event"] == "rpc_result" and v["error_code"] == 10 for v in rows), 2)
        self.assertEqual(sum(v["event"] == "rpc_result" and v["error_code"] == 12 for v in rows), 1)
        self.assertNotIn("WRONG_TOKEN", json.dumps(rows))

    async def test_permanent_sink_failure_is_bounded_and_cannot_change_rpc_reply(self):
        logger = self.logger(M.Service.Storage, capacity=1, failed=True)
        async def echo(payload, context):
            return payload
        _, port = await self.server({"echo": echo}, diagnostics=logger)
        client = RPC.Client(PROTOCOL, "127.0.0.1", port, diagnostics=logger)
        for index in range(3):
            self.assertEqual(await client.call("echo", b"actual", correlation_id=M.make_trace_id(1, 2, 60+index).view()), b"actual")
        self.assertTrue(logger.drain().failed)
        stats = logger.stats()
        self.assertFalse(stats.healthy)
        self.assertEqual(stats.pending, 1)
        self.assertGreater(stats.dropped, 0)
        self.assertEqual(stats.seen, stats.emitted+stats.suppressed+stats.dropped+stats.pending)
        self.assertEqual(client.inflight, 0)

        parts, writes, fail = [], 0, True
        def storm_write(data):
            nonlocal writes
            writes += 1
            if fail:
                return M.WriteResult(0, M.WriteState.Failed)
            parts.append(bytes(data))
            return M.WriteResult(len(data), M.WriteState.Progress)
        storm = M.StructuredLog(M.Config(M.Service.Storage, 2, 8), storm_write)
        calls = 0
        async def refuse(payload, context):
            nonlocal calls
            calls += 1
            raise RPC.RpcError(RPC.OUTCOME_UNKNOWN if payload == b"critical" else RPC.OVERLOADED,
                               retryable=True)
        _, storm_port = await self.server({"refuse": refuse}, diagnostics=storm)
        flooding = RPC.Client(PROTOCOL, "127.0.0.1", storm_port, diagnostics=storm)
        for index in range(65):
            critical = index == 32
            with self.assertRaises(RPC.RpcError) as error:
                await flooding.call("refuse", b"critical" if critical else b"ordinary",
                    correlation_id=M.make_trace_id(2, 3, 2000+index).view())
            self.assertEqual(error.exception.status, RPC.OUTCOME_UNKNOWN if critical else RPC.OVERLOADED)
            if critical:
                self.assertFalse(error.exception.retryable)
        self.assertEqual(calls, 65)
        self.assertEqual(writes, 0)
        before = storm.stats()
        self.assertEqual(before.seen, 130)
        self.assertEqual(before.codes[0].seen, 0)
        self.assertEqual(before.codes[4].seen, 128)
        self.assertEqual(before.codes[9].seen, 2)
        self.assertGreater(before.suppressed, 0)
        self.assertEqual(before.pending_critical, 1)
        self.assertLessEqual(before.pending, 3)
        self.assertEqual(before.seen, before.emitted+before.suppressed+before.dropped+before.pending)
        self.assertTrue(storm.drain().failed)
        self.assertEqual(storm.stats().pending, before.pending)
        self.assertEqual(storm.stats().pending_critical, 1)
        fail = False
        self.assertEqual(storm.drain(4096).records, before.pending)
        after = storm.stats()
        self.assertEqual(after.pending, 0)
        self.assertEqual(after.codes[9].emitted, 1)
        self.assertEqual(after.seen, after.emitted+after.suppressed+after.dropped+after.pending)
        selected = [strict_record(line) for line in b"".join(parts).splitlines()]
        self.assertEqual(sum(row["error_code"] == 9 for row in selected), 1)
        self.assertTrue(any(row["error_code"] == 9 and row["request_id"] == 2032 for row in selected))


def main():
    global M, RPC, PROTOCOL, CPP_XML
    parser = argparse.ArgumentParser()
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument("--descriptor", type=Path, required=True)
    parser.add_argument("--cpp-xml", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.repository_root))
    sys.dont_write_bytecode = True
    from shared.runtime import structured_log, rpc
    from shared.runtime.protocol import Protocol
    M, RPC, PROTOCOL, CPP_XML = structured_log, rpc, Protocol(args.descriptor), args.cpp_xml
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    report = dict(passed=result.wasSuccessful(), tests_run=result.testsRun,
                  failures=len(result.failures), errors=len(result.errors), skipped=len(result.skipped),
                  scope="Actual shared RPC loopback and actual C++ XML; role-named Python peers are not production business-chain proof")
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2)+"\n")
    return 0 if report["passed"] and not report["skipped"] else 1

if __name__ == "__main__":
    raise SystemExit(main())

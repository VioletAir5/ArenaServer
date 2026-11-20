#!/usr/bin/env python3
"""Strict traceparent metadata and unchanged real loopback RPC propagation."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import time
import unittest

TRACE = RPC = METRICS = PROTOCOL = None
HEADER = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


def bad_headers():
    return (None, b"header", "", HEADER.upper(), HEADER[:-1], HEADER + "0",
            "01" + HEADER[2:], "ff" + HEADER[2:], HEADER + "\n",
            HEADER.replace("-", "_", 1), HEADER[:3] + "0" * 32 + HEADER[35:],
            HEADER[:36] + "0" * 16 + HEADER[52:], HEADER[:-2] + "gg",
            "界" + HEADER[1:], " " + HEADER[1:], HEADER[:-1] + "\0",
            "private-token-canary", "x" * 4096)


def metric_value(registry, direction, status):
    expected = (f'arena_rpc_{direction}_results_total'
                f'{{service="{registry.service}",status="{status}"}} ')
    return int(next(line[len(expected):] for line in registry.render().decode().splitlines()
                    if line.startswith(expected)))


class TraceParentContract(unittest.TestCase):
    def test_exact_canonical_header_preserves_all_flag_bits_without_generation(self):
        for flags in range(256):
            header = HEADER[:-2] + f"{flags:02x}"
            parent = TRACE.TraceParent(header)
            self.assertEqual(parent.value, header)
            self.assertNotIn(header, repr(parent))
            with self.assertRaises(AttributeError):
                parent.value = HEADER
        self.assertEqual(TRACE.TraceParent("00-" + "0" * 31 + "1-" + "0" * 15 + "1-00").value,
                         "00-" + "0" * 31 + "1-" + "0" * 15 + "1-00")

    def test_malformed_supplied_metadata_is_refused_without_echo(self):
        for header in bad_headers():
            with self.assertRaises(ValueError) as caught:
                TRACE.TraceParent(header)
            self.assertEqual(str(caught.exception), "invalid traceparent")


class PythonTraceParentRpc(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.servers, self.clients = [], []
        self.baseline_fds = len(os.listdir("/proc/self/fd"))

    async def asyncTearDown(self):
        for server in reversed(self.servers):
            await server.close(grace=.05)
            self.assertEqual(server.inflight, 0)
            self.assertFalse(server._writers)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertTrue(all(client.inflight == 0 for client in self.clients))
        self.assertEqual(len(os.listdir("/proc/self/fd")), self.baseline_fds)

    async def server(self, handlers, **kwargs):
        server = RPC.Server(PROTOCOL, handlers, **kwargs)
        self.servers.append(server)
        return server, await server.start()

    def client(self, port, protocol=None, **kwargs):
        client = RPC.Client(protocol or PROTOCOL, "127.0.0.1", port, **kwargs)
        self.clients.append(client)
        return client

    async def drained(self, server):
        deadline = time.monotonic() + 1
        while server.inflight:
            self.assertLess(time.monotonic(), deadline)
            await asyncio.sleep(.001)

    def recording_protocol(self, captured):
        class RecordingProtocol:
            Response = PROTOCOL.Response

            @staticmethod
            def Request(**kwargs):
                request = PROTOCOL.Request(**kwargs)
                captured.append(request)
                return request
        return RecordingProtocol()

    async def raw_call(self, port, request):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            await asyncio.wait_for(RPC._write(writer, request), 1)
            return PROTOCOL.Response.FromString(await asyncio.wait_for(RPC._read(reader), 1))
        finally:
            await RPC._close(writer, time.monotonic() + .5)

    async def test_authenticated_downstream_hop_preserves_header_deadline_and_metrics(self):
        contexts, wire = [], []
        server_metrics, child_metrics = METRICS.Registry("storage"), METRICS.Registry("lobby")
        async def echo(payload, context):
            contexts.append(context)
            return payload
        downstream, downstream_port = await self.server({"echo": echo}, service="storage",
            caller_tokens={"lobby": "S" * 48}, metrics=server_metrics)
        child = self.client(downstream_port, self.recording_protocol(wire), service_token="S" * 48,
            caller_service="lobby", target_service="storage", metrics=child_metrics)
        async def forward(payload, context):
            contexts.append(context)
            return await child.call("echo", payload, context=context, timeout=5,
                                    idempotency_key=context.idempotency_key)
        upstream, port = await self.server({"forward": forward}, service="lobby",
            caller_tokens={"gateway": "G" * 48})
        client = self.client(port, self.recording_protocol(wire), service_token="G" * 48,
            caller_service="gateway", target_service="lobby")
        for index, flags in enumerate(("00", "01", "fe", "ff")):
            header = HEADER[:-2] + flags
            parent = RPC.Context(9000, "same-correlation", time.monotonic() + 1,
                                 "same-key", ("gateway",), TRACE.TraceParent(header))
            self.assertEqual(await client.call("forward", b"same-payload", context=parent,
                                              idempotency_key=parent.idempotency_key), b"same-payload")
            await self.drained(upstream)
            await self.drained(downstream)
            first, second = contexts[index * 2:index * 2 + 2]
            self.assertEqual(first.trace_parent.value, header)
            self.assertEqual(second.trace_parent.value, header)
            self.assertEqual(first.correlation_id, parent.correlation_id)
            self.assertEqual(second.correlation_id, parent.correlation_id)
            self.assertEqual(second.idempotency_key, parent.idempotency_key)
            self.assertEqual(second.service_path, ("gateway", "lobby", "storage"))
            self.assertLessEqual(first.deadline, parent.deadline + .005)
            self.assertLessEqual(second.deadline, parent.deadline + .005)
            self.assertEqual([request.traceparent for request in wire[-2:]], [header, header])
        self.assertEqual(metric_value(server_metrics, "server", RPC.OK), 4)
        self.assertEqual(metric_value(child_metrics, "client", RPC.OK), 4)

    async def test_absent_parent_preserves_legacy_wire_and_context(self):
        contexts, captured = [], []
        async def echo(payload, context):
            contexts.append(context)
            return payload
        server, port = await self.server({"echo": echo})
        client = self.client(port, self.recording_protocol(captured))
        self.assertEqual(await client.call("echo", b"legacy"), b"legacy")
        parent = RPC.Context(7, "old-context", time.monotonic() + 1, "unused-parent-key")
        self.assertIsNone(parent.trace_parent)
        self.assertEqual(await client.call("echo", b"context", context=parent,
                                          idempotency_key="explicit-key"), b"context")
        await self.drained(server)
        for index, (request, context) in enumerate(zip(captured, contexts)):
            self.assertEqual(request.traceparent, "")
            self.assertIsNone(context.trace_parent)
            self.assertNotIn(13, [field.number for field, _ in request.ListFields()])
            expected = PROTOCOL.Request(request_id=index + 1,
                correlation_id="rpc-1" if index == 0 else "old-context",
                deadline_unix_ms=request.deadline_unix_ms, method="echo",
                idempotency_key="" if index == 0 else "explicit-key",
                payload=b"legacy" if index == 0 else b"context", service_token="")
            self.assertEqual(request.SerializeToString(), expected.SerializeToString())
        self.assertLessEqual(contexts[-1].deadline, parent.deadline + .005)

    async def test_bad_wire_parent_is_invalid_argument_before_handler(self):
        calls = 0
        async def echo(payload, context):
            nonlocal calls
            calls += 1
            return payload
        server, port = await self.server({"echo": echo}, service="storage",
            caller_tokens={"lobby": "S" * 48})
        for index, header in enumerate(value for value in bad_headers()
                                       if type(value) is str and value):
            request = PROTOCOL.Request(request_id=index + 1, correlation_id="safe-correlation",
                deadline_unix_ms=int(time.time() * 1000 + 1000), method="echo",
                payload=b"private-payload-canary", service_token="S" * 48,
                protocol_version=RPC.PROTOCOL_VERSION, caller_service="lobby",
                target_service="storage", service_path=["lobby"], traceparent=header)
            response = await self.raw_call(port, request)
            self.assertEqual(response.status, RPC.INVALID_ARGUMENT)
            self.assertEqual(response.payload, b"")
            self.assertNotIn(b"private-", response.SerializeToString())
        await self.drained(server)
        self.assertEqual(calls, 0)

    async def test_bad_local_context_is_rejected_before_connect_and_counted_once(self):
        async def echo(payload, context):
            self.fail("invalid local metadata reached the server")
        server, port = await self.server({"echo": echo})
        registry = METRICS.Registry("gateway")
        client = self.client(port, metrics=registry)
        for header in (HEADER, "private-token-canary", b"header", 1, True):
            context = RPC.Context(1, "safe-correlation", time.monotonic() + 1,
                                  "", trace_parent=header)
            with self.assertRaises(RPC.RpcError) as caught:
                await client.call("echo", context=context)
            self.assertEqual(caught.exception.status, RPC.INVALID_ARGUMENT)
            self.assertEqual(str(caught.exception), "RPC request failed")
        self.assertEqual(server.accepted, 0)
        self.assertEqual(client.inflight, 0)
        self.assertEqual(metric_value(registry, "client", RPC.INVALID_ARGUMENT), 5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument("--descriptor", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.repository_root))
    global TRACE, RPC, METRICS, PROTOCOL
    from shared.runtime import trace_context as TRACE, rpc as RPC, metrics as METRICS
    from shared.runtime.protocol import Protocol
    PROTOCOL = Protocol(args.descriptor)
    field = PROTOCOL.Request.DESCRIPTOR.fields_by_name.get("traceparent")
    if field is None or field.number != 13 or field.type != field.TYPE_STRING:
        raise RuntimeError("traceparent descriptor field is required")
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__]))
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(dict(tests=result.testsRun,
            failures=len(result.failures), errors=len(result.errors), skipped=len(result.skipped),
            success=result.wasSuccessful()), indent=2) + "\n")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    raise SystemExit(main())

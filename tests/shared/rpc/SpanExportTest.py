#!/usr/bin/env python3
"""Normal authenticated RPC spans reach a bounded local OTLP HTTP receiver."""
import argparse
import asyncio
import json
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest

RPC = SPANS = BRIDGE = PROTOCOL = None
PARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-02"
TOKEN = "s" * 48


class BridgeEndpoint(unittest.TestCase):
    def test_only_an_explicit_loopback_otlp_http_endpoint_is_valid(self):
        self.assertEqual(BRIDGE._endpoint("http://127.0.0.1:4318/v1/traces"), ("127.0.0.1", 4318))
        self.assertEqual(BRIDGE._endpoint("http://[::1]:4318/v1/traces"), ("::1", 4318))
        for endpoint in ("http://localhost:4318/v1/traces", "https://127.0.0.1:4318/v1/traces",
                         "http://127.0.0.1/v1/traces", "http://127.0.0.1:4318/v1/metrics",
                         "http://192.0.2.1:4318/v1/traces", "http://name@127.0.0.1:4318/v1/traces",
                         "http://127.0.0.1:4318/v1/traces?x=1"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                BRIDGE._endpoint(endpoint)

    def test_disabled_tracer_does_not_create_socket(self):
        self.assertIsNone(SPANS.configured_tracer("storage", {}))
        with self.assertRaises(ValueError):
            SPANS.configured_tracer("storage", {"ARENA_TRACE_SPAN_SOCKET": "relative"})


class SpanExport(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="arena-spans-")
        self.addCleanup(self.scratch.cleanup)
        self.path = Path(self.scratch.name) / "spans.sock"
        self.requests = []
        self.reply = b"{}"
        self.receiver = await asyncio.start_server(self.receive, "127.0.0.1", 0)
        self.addAsyncCleanup(self.stop_receiver)
        port = self.receiver.sockets[0].getsockname()[1]
        self.bridge = BRIDGE.Bridge(self.path, f"http://127.0.0.1:{port}/v1/traces", batch=8)
        self.addAsyncCleanup(self.bridge.close)
        await self.bridge.start()

    async def stop_receiver(self):
        self.receiver.close()
        await self.receiver.wait_closed()

    async def receive(self, reader, writer):
        try:
            lines = (await reader.readuntil(b"\r\n\r\n")).split(b"\r\n")
            method, path, _ = lines[0].split(b" ")
            headers = {key.lower(): value.strip() for key, value in
                       (line.split(b":", 1) for line in lines[1:] if line)}
            payload = await reader.readexactly(int(headers[b"content-length"]))
            self.requests.append((method, path, headers[b"content-type"], payload))
            writer.write((f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                          f"Content-Length: {len(self.reply)}\r\nConnection: close\r\n\r\n").encode() + self.reply)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def wait_for(self, condition):
        limit = time.monotonic() + 1
        while not condition():
            self.assertLess(time.monotonic(), limit)
            await asyncio.sleep(.001)

    def tracer(self):
        tracer = SPANS.Tracer("storage", self.path)
        self.addCleanup(tracer.close)
        return tracer

    async def test_authenticated_spans_have_terminal_status_and_resolved_parent(self):
        tracer = self.tracer()
        contexts = []
        async def lookup(payload, context):
            contexts.append(context.trace_parent)
            if payload == b"expected domain conflict":
                raise RPC.RpcError(RPC.CONFLICT)
            return b"database-result-canary"

        service = RPC.Server(PROTOCOL, {"player.get": lookup}, service="storage",
                             caller_tokens={"lobby": TOKEN}, tracer=tracer)
        self.addAsyncCleanup(service.close)
        port = await service.start()
        opts = dict(caller_service="lobby", target_service="storage")
        client = RPC.Client(PROTOCOL, "127.0.0.1", port, service_token=TOKEN, **opts)
        denied = RPC.Client(PROTOCOL, "127.0.0.1", port, service_token="x" * 48, **opts)
        parent = RPC.Context(1, "correlation-canary", time.monotonic() + 1,
                             "idempotency-canary", ("lobby",), RPC.TraceParent(PARENT))
        self.assertEqual(await client.call("player.get", b"request-payload-canary", context=parent),
                         b"database-result-canary")
        with self.assertRaises(RPC.RpcError) as conflict:
            await client.call("player.get", b"expected domain conflict", context=parent)
        self.assertEqual(conflict.exception.status, RPC.CONFLICT)
        with self.assertRaises(RPC.RpcError) as unauthenticated:
            await denied.call("player.get", b"ignored", context=parent)
        self.assertEqual(unauthenticated.exception.status, RPC.UNAUTHENTICATED)
        await client.call("player.get", b"ordinary trace-free request")
        await self.wait_for(lambda: self.bridge.counts.exported == 2)
        await service.close()
        await self.bridge.close()
        self.assertFalse(self.path.exists())
        self.assertEqual((tracer.sent, tracer.dropped), (2, 0))
        self.assertEqual(self.bridge.counts.received, 2)
        self.assertIsNone(contexts[2])
        spans = []
        for method, path, content_type, raw in self.requests:
            self.assertEqual((method, path, content_type), (b"POST", b"/v1/traces", b"application/json"))
            for secret in (TOKEN, "correlation-canary", "idempotency-canary", "request-payload-canary",
                           "database-result-canary", "expected domain conflict"):
                self.assertNotIn(secret.encode(), raw)
            resource, = json.loads(raw)["resourceSpans"]
            self.assertEqual(resource["resource"]["attributes"],
                             [{"key": "service.name", "value": {"stringValue": "storage"}}])
            scope, = resource["scopeSpans"]
            self.assertEqual(scope["scope"]["name"], "arena.tracing")
            spans.extend(scope["spans"])
        self.assertEqual([span["status"]["code"] for span in spans], [1, 2])
        self.assertNotEqual(spans[0]["spanId"], spans[1]["spanId"])
        for span, context in zip(spans, contexts[:2], strict=True):
            self.assertEqual(span["traceId"], PARENT[3:35])
            self.assertEqual(span["parentSpanId"], PARENT[36:52])
            self.assertEqual(span["spanId"], context.value[36:52])
            self.assertEqual((span["name"], span["kind"], span["flags"]), ("player.get", 2, 3))
            self.assertGreaterEqual(int(span["endTimeUnixNano"]), int(span["startTimeUnixNano"]))

    async def test_owner_finish_is_idempotent_and_shutdown_drains_to_receiver(self):
        tracer = self.tracer()
        parent = RPC.TraceParent(PARENT)
        for _ in range(2):
            span = tracer.start_server("match.save_result", parent)
            span.finish(False)
            span.finish(True)
        await self.bridge.close()
        self.assertEqual(self.bridge.counts.exported, 2)
        self.assertEqual(self.bridge.counts.export_failed, 0)
        self.assertEqual((tracer.sent, tracer.dropped), (2, 0))

    async def test_partial_success_and_invalid_datagram_are_accounted(self):
        self.reply = b'{"partialSuccess":{"rejectedSpans":"1"}}'
        tracer = self.tracer()
        parent = RPC.TraceParent(PARENT)
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
            sender.sendto(b"x" * (SPANS.MAX_RECORD_BYTES + 1), str(self.path))
        span = tracer.start_server("match.save_result", parent)
        span.finish(False)
        second = tracer.start_server("match.save_result", parent)
        second.finish(False)
        await self.bridge.close()
        self.assertEqual(self.bridge.counts.received, 3)
        self.assertEqual(self.bridge.counts.invalid, 1)
        self.assertEqual(self.bridge.counts.exported, 1)
        self.assertEqual(self.bridge.counts.export_failed, 1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument("--descriptor", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.repository_root))
    from shared.runtime import rpc as RPC, span as SPANS
    from shared.runtime.protocol import Protocol
    from tools.runtime import ExportSpans as BRIDGE

    PROTOCOL = Protocol(args.descriptor)
    unittest.main(argv=[sys.argv[0]], verbosity=2)

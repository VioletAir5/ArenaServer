#!/usr/bin/env python3
"""Fixed metric boundaries and real loopback RPC/HTTP ownership regressions."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

M = RPC = HEALTH = PROTOCOL = None


def samples(registry):
    return {line.rsplit(" ", 1)[0]: line.rsplit(" ", 1)[1]
            for line in registry.render().decode("ascii").splitlines()
            if not line.startswith("#")}


def value(registry, name, labels=""):
    return samples(registry)[f'{name}{{service="{registry.service}"{labels}}}']


class MetricContract(unittest.TestCase):
    def test_zero_series_closed_labels_and_unknown_gauges(self):
        for service in ("gateway", "lobby", "room", "storage", "auth"):
            registry = M.Registry(service)
            rows = samples(registry)
            self.assertEqual(len(rows), 73)
            self.assertTrue(all(number == "0" for number in rows.values()))
            for direction in ("server", "client"):
                for status in range(13):
                    self.assertEqual(value(registry, f"arena_rpc_{direction}_results_total",
                                           f',status="{status}"'), "0")
            self.assertNotIn("arena_rpc_active{", registry.render().decode())
            with self.assertRaises(AttributeError):
                registry.service = "token-canary"
        for service in ("match", "", "storage\nsecret", "arbitrary-node", None, True):
            with self.assertRaises(ValueError):
                M.Registry(service)

    def test_inclusive_buckets_and_exact_integer_nanosecond_sum(self):
        bounds = (1_000_000, 5_000_000, 10_000_000, 25_000_000, 50_000_000,
                  100_000_000, 200_000_000, 500_000_000, 1_000_000_000,
                  2_000_000_000, 5_000_000_000, 10_000_000_000)
        labels = ("0.001", "0.005", "0.01", "0.025", "0.05", "0.1", "0.2",
                  "0.5", "1", "2", "5", "10")
        observed = [0] + [point for bound in bounds for point in (bound - 1, bound, bound + 1)]
        registry = M.Registry("storage")
        for index, duration in enumerate(observed):
            for direction in ("server", "client"):
                self.assertTrue(registry.observe_rpc(direction, index % 13, duration))
            self.assertTrue(registry.observe_tick_durable_ack_lag(duration))
        for name in ("arena_rpc_server_duration_seconds", "arena_rpc_client_duration_seconds",
                     "arena_tick_durable_ack_lag_seconds"):
            for bound, label in zip(bounds, labels):
                self.assertEqual(int(value(registry, name + "_bucket", f',le="{label}"')),
                                 sum(duration <= bound for duration in observed))
            self.assertEqual(int(value(registry, name + "_bucket", ',le="+Inf"')), len(observed))
            self.assertEqual(int(value(registry, name + "_count")), len(observed))
            self.assertEqual(Decimal(value(registry, name + "_sum")),
                             Decimal(sum(observed)) / Decimal(1_000_000_000))

    def test_saturation_skips_entire_observation_and_marks_invalid(self):
        registry = M.Registry("storage")
        maximum = (1 << 64) - 1
        self.assertTrue(registry.observe_rpc("server", 0, maximum))
        self.assertFalse(registry.observe_rpc("server", 2, 1))
        self.assertTrue(registry.observe_tick_durable_ack_lag(maximum))
        self.assertFalse(registry.observe_tick_durable_ack_lag(1))
        self.assertEqual(value(registry, "arena_rpc_server_duration_seconds_count"), "1")
        self.assertEqual(value(registry, "arena_rpc_server_duration_seconds_bucket", ',le="+Inf"'), "1")
        self.assertEqual(value(registry, "arena_rpc_server_duration_seconds_sum"), "18446744073.709551615")
        self.assertEqual(value(registry, "arena_rpc_server_results_total", ',status="0"'), "1")
        self.assertEqual(value(registry, "arena_rpc_server_results_total", ',status="2"'), "0")
        self.assertEqual(value(registry, "arena_metrics_saturated"), "1")
        self.assertEqual(value(registry, "arena_metrics_invalid_samples_total"), "2")

    def test_rejected_labels_samples_and_maximum_gauges_remain_bounded(self):
        registry = M.Registry("storage")
        for direction, status, duration in (("server", 13, 1), ("client", -1, 1),
                                            ("token-canary", 0, 1), ("server", True, 1),
                                            ("server", 0, -1), ("server", 0, 1.0),
                                            ("server", 0, (1 << 64)), ("server", 0, True)):
            self.assertFalse(registry.observe_rpc(direction, status, duration))
        self.assertFalse(registry.set_gauge("arena_player_token-canary", 1))
        self.assertFalse(registry.set_gauge("arena_rpc_active", -1))
        self.assertFalse(registry.set_gauge("arena_rpc_active", True))
        for name in M.GAUGES:
            self.assertTrue(registry.set_gauge(name, (1 << 64) - 1))
        rendered = registry.render()
        self.assertLessEqual(len(rendered), 16384)
        lines = rendered.decode("ascii").splitlines()
        self.assertTrue(all(len(line) < 128 for line in lines))
        for index, line in enumerate(lines):
            if line.startswith("# TYPE "):
                self.assertGreater(index, 0)
                self.assertTrue(lines[index - 1].startswith("# HELP " + line.split()[2] + " "))
        self.assertNotIn(b"token-canary", rendered)
        self.assertNotIn(b"room=", rendered)
        self.assertNotIn(b"player=", rendered)
        self.assertEqual(value(registry, "arena_metrics_invalid_samples_total"), "11")
        self.assertEqual(value(registry, "arena_rpc_server_duration_seconds_count"), "0")

    def test_concurrent_recording_and_render_keep_result_conservation(self):
        registry = M.Registry("storage")
        def record(index):
            for _ in range(250):
                registry.observe_rpc("server", index % 13, 1000)
                registry.render()
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(record, range(4)))
        count = int(value(registry, "arena_rpc_server_duration_seconds_count"))
        self.assertEqual(count, 1000)
        self.assertEqual(sum(int(value(registry, "arena_rpc_server_results_total",
                                       f',status="{status}"')) for status in range(13)), count)
        self.assertEqual(Decimal(value(registry, "arena_rpc_server_duration_seconds_sum")), Decimal(".001"))


class RpcAndHttpMetrics(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.servers, self.healths, self.clients = [], [], []
        self.fd_before = len(os.listdir("/proc/self/fd"))

    async def asyncTearDown(self):
        for health in reversed(self.healths):
            await health.close()
            self.assertFalse(health._writers)
        for server in reversed(self.servers):
            await server.close(grace=.02)
            self.assertEqual(server.inflight, 0)
            self.assertEqual(server.peers, 0)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertTrue(all(client.inflight == 0 for client in self.clients))
        self.assertEqual(len(os.listdir("/proc/self/fd")), self.fd_before)

    async def server(self, handlers, registry):
        server = RPC.Server(PROTOCOL, handlers, service="storage",
                            caller_tokens={"gateway": "G" * 48}, metrics=registry)
        self.servers.append(server)
        return server, await server.start()

    def client(self, port, registry):
        client = RPC.Client(PROTOCOL, "127.0.0.1", port, caller_service="gateway",
                            target_service="storage", service_token="G" * 48, metrics=registry)
        self.clients.append(client)
        return client

    async def health(self, metrics=None):
        health = HEALTH.HealthServer(lambda: dict(alive=True, ready=True),
                                    max_connections=2, timeout=.2, metrics=metrics)
        self.healths.append(health)
        return await health.start()

    async def http(self, port, target="/metrics", method="GET", extra=""):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            writer.write(f"{method} {target} HTTP/1.1\r\nHost: localhost\r\n{extra}\r\n".encode())
            await writer.drain()
            raw = await asyncio.wait_for(reader.read(), 1)
        finally:
            writer.close()
            await writer.wait_closed()
        header, body = raw.split(b"\r\n\r\n", 1)
        lines = header.decode().split("\r\n")
        headers = dict(line.split(": ", 1) for line in lines[1:])
        self.assertEqual(int(headers["Content-Length"]), len(body))
        return int(lines[0].split(" ")[1]), headers, body

    async def drained(self, server):
        deadline = time.monotonic() + 1
        while server.inflight:
            self.assertLess(time.monotonic(), deadline)
            await asyncio.sleep(.001)

    async def test_real_authenticated_rpc_all_terminal_statuses_then_exact_http_scrape(self):
        server_metrics, client_metrics = M.Registry("storage"), M.Registry("gateway")
        async def result(payload, context):
            if payload[0]:
                raise RPC.RpcError(payload[0])
            return payload
        server, port = await self.server({"result": result}, server_metrics)
        client = self.client(port, client_metrics)
        for status in range(13):
            if status:
                with self.assertRaises(RPC.RpcError) as caught:
                    await client.call("result", bytes([status]))
                self.assertEqual(caught.exception.status, status)
            else:
                self.assertEqual(await client.call("result", b"\0"), b"\0")
        await self.drained(server)
        for registry, direction in ((server_metrics, "server"), (client_metrics, "client")):
            self.assertEqual(value(registry, f"arena_rpc_{direction}_duration_seconds_count"), "13")
            for status in range(13):
                self.assertEqual(value(registry, f"arena_rpc_{direction}_results_total",
                                       f',status="{status}"'), "1")
        def render():
            server_metrics.set_gauge("arena_rpc_active", server.inflight)
            server_metrics.set_gauge("arena_rpc_peers", server.peers)
            return server_metrics.render()
        health_port = await self.health(render)
        status, headers, body = await self.http(health_port)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/plain; version=0.0.4; charset=utf-8")
        self.assertLessEqual(len(body), 16384)
        self.assertIn(b'arena_rpc_active{service="storage"} 0\n', body)
        for target in ("/health/alive", "/health/ready", "/health/config"):
            status, headers, body = await self.http(health_port, target)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertTrue(json.loads(body)["ready"])
        for target in ("/metrics/", "/metrics?player=1"):
            self.assertEqual((await self.http(health_port, target))[0], 404)
        self.assertEqual((await self.http(health_port, method="POST"))[0], 405)
        self.assertEqual((await self.http(health_port, extra="Content-Length: 1\r\n"))[0], 400)
        disabled_port = await self.health()
        self.assertEqual((await self.http(disabled_port))[0], 404)

    async def test_cancelled_call_and_server_cleanup_count_only_once(self):
        entered = asyncio.Event()
        async def wait(payload, context):
            entered.set()
            await asyncio.Event().wait()
        server_metrics, client_metrics = M.Registry("storage"), M.Registry("gateway")
        server, port = await self.server({"wait": wait}, server_metrics)
        client = self.client(port, client_metrics)
        pending = asyncio.create_task(client.call("wait", timeout=.5))
        await asyncio.wait_for(entered.wait(), 1)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        await self.drained(server)
        self.assertEqual(value(client_metrics, "arena_rpc_client_results_total", ',status="6"'), "1")
        self.assertEqual(value(server_metrics, "arena_rpc_server_results_total", ',status="6"'), "1")
        self.assertEqual(value(server_metrics, "arena_rpc_server_duration_seconds_count"), "1")

    async def test_observer_failure_cannot_change_rpc_and_bad_scrape_is_bounded(self):
        async def echo(payload, context):
            return payload
        server, port = await self.server({"echo": echo}, M.Registry("storage"))
        client = self.client(port, M.Registry("gateway"))
        with patch.object(M.Registry, "observe_rpc", side_effect=RuntimeError("private-canary")):
            self.assertEqual(await client.call("echo", b"unchanged"), b"unchanged")
        await self.drained(server)
        for renderer in (lambda: b"x" * 16385, lambda: "wrong-type",
                         lambda: (_ for _ in ()).throw(RuntimeError("private-canary"))):
            health_port = await self.health(renderer)
            status, headers, body = await self.http(health_port)
            self.assertEqual(status, 503)
            self.assertNotIn(b"private-canary", body)
            self.assertLess(len(body), 128)

    def test_metrics_registry_must_match_configured_local_service(self):
        with self.assertRaises(ValueError):
            RPC.Server(PROTOCOL, {}, service="storage", caller_tokens={"gateway": "G" * 48},
                       metrics=M.Registry("gateway"))
        with self.assertRaises(ValueError):
            RPC.Client(PROTOCOL, "127.0.0.1", 1, caller_service="gateway",
                       target_service="storage", metrics=M.Registry("storage"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument("--descriptor", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.repository_root))
    global M, RPC, HEALTH, PROTOCOL
    from shared.runtime import metrics as M, rpc as RPC, health as HEALTH
    from shared.runtime.protocol import Protocol
    PROTOCOL = Protocol(args.descriptor)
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

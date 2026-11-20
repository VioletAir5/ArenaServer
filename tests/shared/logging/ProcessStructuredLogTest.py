#!/usr/bin/env python3
"""Healthy local datagram and optional process-log lifecycle regression."""
import argparse
import asyncio
import fcntl
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch


LOG = PROCESS = None


def event(request):
    return LOG.TypedEvent(
        request_id=request, rpc_request_id=request + 100,
        trace=LOG.make_trace_id(1, 2, request),
        timestamp_unix_ms=1700000000123, duration_ns=42)


def descriptors():
    return {int(value) for value in os.listdir("/proc/self/fd")
            if os.path.exists("/proc/self/fd/" + value)}


class ProcessStructuredLogTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.baseline = descriptors()
        self.directory = tempfile.TemporaryDirectory(prefix="arena-python-log-")
        self.path = os.path.join(self.directory.name, "log.sock")
        self.collector = socket.socket(
            socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK | socket.SOCK_CLOEXEC)
        self.collector.bind(self.path)
        self.owners = []
        self.writers = []

    async def asyncTearDown(self):
        for owner in self.owners:
            await owner.close()
        for writer in self.writers:
            writer.close()
        self.collector.close()
        self.directory.cleanup()
        self.assertEqual(descriptors(), self.baseline)

    def owner(self):
        with patch.dict(os.environ, {PROCESS.SOCKET_ENV: self.path}):
            owner = PROCESS.ProcessStructuredLog(LOG.Service.Storage)
        self.owners.append(owner)
        return owner

    async def receive(self):
        return await asyncio.wait_for(
            asyncio.get_running_loop().sock_recv(self.collector, 4097), 1)

    def test_sender_preserves_raw_record_and_kernel_descriptor_flags(self):
        before = descriptors()
        writer = PROCESS.UnixDatagramWriter(self.path)
        self.writers.append(writer)
        added = descriptors() - before
        self.assertEqual(len(added), 1)
        descriptor = added.pop()
        self.assertTrue(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_NONBLOCK)
        self.assertTrue(fcntl.fcntl(descriptor, fcntl.F_GETFD) & fcntl.FD_CLOEXEC)
        expected = LOG.encode(LOG.Service.Storage, event(11))
        outcome = writer(expected)
        self.assertEqual(outcome, LOG.WriteResult(len(expected), LOG.WriteState.Progress))
        actual = self.collector.recv(4097)
        self.assertEqual(actual, expected)
        self.assertEqual(actual.count(b"\n"), 1)
        row = json.loads(actual)
        self.assertEqual(row["service"], "storage")
        self.assertEqual(row["request_id"], 11)
        self.assertEqual(row["error_code"], 0)
        self.assertIsNone(row["player_hash"])
        writer.close()
        writer.close()
        self.assertEqual(descriptors(), before)

    async def test_unconfigured_process_has_no_descriptor_task_or_close_report(self):
        before = descriptors()
        tasks = asyncio.all_tasks()
        with patch.dict(os.environ):
            os.environ.pop(PROCESS.SOCKET_ENV, None)
            owner = PROCESS.ProcessStructuredLog(LOG.Service.Storage)
        self.owners.append(owner)
        self.assertIsNone(owner.logger)
        owner.start()
        self.assertIsNone(await owner.close())
        self.assertIsNone(await owner.close())
        self.assertEqual(asyncio.all_tasks(), tasks)
        self.assertEqual(descriptors(), before)

    async def test_periodic_drain_reaches_healthy_collector(self):
        owner = self.owner()
        owner.start()
        self.assertEqual(owner.logger.emit(event(21)), LOG.EmitResult.Queued)
        actual = await self.receive()
        self.assertEqual(actual, LOG.encode(LOG.Service.Storage, event(21)))
        stats = await owner.close()
        self.assertEqual((stats.seen, stats.emitted, stats.pending), (1, 1, 0))
        self.assertEqual(stats.sink_failures, 0)
        self.assertFalse(stats.accepting)
        self.assertTrue(stats.healthy)
        self.assertFalse(owner.drain_failed)
        self.assertTrue(owner._task.done())

    async def test_immediate_close_drains_once_in_order(self):
        owner = self.owner()
        owner.start()
        for request in (31, 32, 33):
            self.assertEqual(owner.logger.emit(event(request)), LOG.EmitResult.Queued)
        # No user yield precedes the shutdown request.
        stats = await owner.close()
        rows = [json.loads(await self.receive()) for _ in range(3)]
        self.assertEqual([row["request_id"] for row in rows], [31, 32, 33])
        self.assertEqual((stats.seen, stats.emitted, stats.pending), (3, 3, 0))
        self.assertEqual((stats.records_written, stats.sink_failures, stats.dropped), (3, 0, 0))
        self.assertEqual(stats.pending_critical, 0)
        self.assertFalse(stats.accepting)
        self.assertIs(await owner.close(), stats)
        self.assertTrue(owner._task.done())
        self.assertEqual(owner.logger.emit(event(34)), LOG.EmitResult.Closed)

    async def test_close_without_start_releases_descriptor_after_final_drain(self):
        before = descriptors()
        owner = self.owner()
        self.assertEqual(owner.logger.emit(event(41)), LOG.EmitResult.Queued)
        stats = await owner.close()
        self.assertEqual(json.loads(await self.receive())["request_id"], 41)
        self.assertEqual((stats.emitted, stats.pending), (1, 0))
        self.assertEqual(descriptors(), before)

    def test_invalid_configuration_reports_fixed_category_without_path(self):
        paths = ("", "relative.sock", "/tmp/\0log.sock", "/" + "x" * 107,
                 "/" + "界" * 36)
        for path in paths:
            with self.assertRaisesRegex(ValueError, "^invalid logging socket path$"):
                PROCESS.UnixDatagramWriter(path)
        with patch.dict(os.environ, {PROCESS.SOCKET_ENV: ""}):
            with self.assertRaisesRegex(ValueError, "^invalid logging socket path$"):
                PROCESS.ProcessStructuredLog(LOG.Service.Storage)


def main():
    global LOG, PROCESS
    parser = argparse.ArgumentParser()
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(args.repository_root.resolve()))
    from shared.runtime import process_structured_log, structured_log
    LOG, PROCESS = structured_log, process_structured_log
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps({
            "status": "PASS" if result.wasSuccessful() else "FAILED_PRESERVED",
            "tests_run": result.testsRun, "failures": len(result.failures),
            "errors": len(result.errors), "skipped": len(result.skipped),
            "scope": "healthy local Python sink and lifecycle only",
            "business_integration": False,
        }, indent=2) + "\n")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())

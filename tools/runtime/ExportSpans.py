#!/usr/bin/env python3
"""Batch local span datagrams into standard OTLP/HTTP requests."""
import argparse
import asyncio
from collections import deque
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import stat
import sys
from urllib.parse import urlsplit

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from shared.runtime.span import MAX_RECORD_BYTES, SCOPE, SERVICES

_MAX_REPLY = 4096
_READ_BURST = 64
_TRACE_ID = re.compile(r"[0-9a-f]{32}", re.ASCII)
_SPAN_ID = re.compile(r"[0-9a-f]{16}", re.ASCII)
_NAME = re.compile(r"[a-z][a-z0-9_.]{0,63}", re.ASCII)
_NANOSECONDS = re.compile(r"[0-9]{1,20}", re.ASCII)


@dataclass
class Counts:
    received: int = 0
    exported: int = 0
    invalid: int = 0
    queue_full: int = 0
    export_failed: int = 0
    drain_timeout: int = 0


def _only(mapping, key):
    entries = mapping[key]
    if type(entries) is not list or len(entries) != 1:
        raise ValueError("expected one OTLP record")
    return entries[0]


def _positive_hex(pattern, text):
    return type(text) is str and pattern.fullmatch(text) is not None and int(text, 16) != 0


def _read_record(raw):
    if not raw.endswith(b"\n") or raw.count(b"\n") != 1 or b"\r" in raw:
        raise ValueError("invalid span framing")
    record = json.loads(raw)
    resource = _only(record, "resourceSpans")
    attribute = _only(resource["resource"], "attributes")
    role = attribute["value"]["stringValue"]
    if attribute["key"] != "service.name" or role not in SERVICES:
        raise ValueError("invalid span resource")
    scoped = _only(resource, "scopeSpans")
    if scoped["scope"]["name"] != SCOPE:
        raise ValueError("invalid span scope")
    span = _only(scoped, "spans")
    trace_id, span_id = span["traceId"], span["spanId"]
    parent_id = span.get("parentSpanId", "")
    kind, status, flags = span["kind"], span["status"]["code"], span.get("flags", 1)
    start, end = span["startTimeUnixNano"], span["endTimeUnixNano"]
    name = span["name"]
    if (not _positive_hex(_TRACE_ID, trace_id) or not _positive_hex(_SPAN_ID, span_id)
            or type(parent_id) is not str
            or parent_id and (not _positive_hex(_SPAN_ID, parent_id) or parent_id == span_id)
            or type(name) is not str or not _NAME.fullmatch(name)
            or type(kind) is not int or kind not in (1, 2, 3)
            or type(status) is not int or status not in (0, 1, 2)
            or type(flags) is not int or not 0 <= flags <= 255
            or any(type(value) is not str or not _NANOSECONDS.fullmatch(value) for value in (start, end))
            or not 0 < int(start) <= int(end) <= (1 << 64) - 1):
        raise ValueError("invalid span")
    # Forward only this compact schema so datagrams cannot smuggle attributes or payloads.
    clean = {"traceId": trace_id, "spanId": span_id, "name": name, "kind": kind,
             "startTimeUnixNano": start, "endTimeUnixNano": end, "status": {"code": status}, "flags": flags}
    if parent_id:
        clean["parentSpanId"] = parent_id
    return role, clean


def _endpoint(value):
    url = urlsplit(value)
    host = url.hostname
    if (url.scheme != "http" or host not in ("127.0.0.1", "::1") or not url.port
            or url.username is not None or url.password is not None
            or url.path != "/v1/traces" or url.query or url.fragment):
        raise ValueError("OTLP endpoint must be explicit loopback HTTP on /v1/traces")
    return host, url.port


def _encode(rows):
    groups = {}
    for role, span in rows:
        groups.setdefault(role, []).append(span)
    resources = [
        {"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": role}}]},
         "scopeSpans": [{"scope": {"name": SCOPE}, "spans": spans}]}
        for role, spans in groups.items()
    ]
    return json.dumps({"resourceSpans": resources}, separators=(",", ":")).encode("ascii")


async def _read_reply_body(reader, headers):
    if headers.get(b"transfer-encoding", b"").lower() == b"chunked":
        body = bytearray()
        while True:
            raw_size = await reader.readuntil(b"\r\n")
            size = int(raw_size.split(b";", 1)[0], 16)
            if size < 0 or size > _MAX_REPLY - len(body):
                raise ValueError("OTLP reply too large")
            if size == 0:
                return body
            body += await reader.readexactly(size)
            if await reader.readexactly(2) != b"\r\n":
                raise ValueError("invalid OTLP chunk")
    if b"content-length" in headers:
        size = int(headers[b"content-length"])
        if not 0 <= size <= _MAX_REPLY:
            raise ValueError("OTLP reply too large")
        return await reader.readexactly(size)
    body = bytearray()
    while len(body) <= _MAX_REPLY:
        data = await reader.read(_MAX_REPLY + 1 - len(body))
        if not data:
            return body
        body += data
    raise ValueError("OTLP reply too large")


async def _post(endpoint, rows):
    host, port = endpoint
    host_header = f"[{host}]" if ":" in host else host
    body = _encode(rows)
    reader, writer = await asyncio.open_connection(host, port, limit=_MAX_REPLY,
        family=socket.AF_INET6 if ":" in host else socket.AF_INET)
    try:
        writer.write(
            f"POST /v1/traces HTTP/1.1\r\nHost: {host_header}:{port}\r\n"
            f"Content-Type: application/json\r\nAccept: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii") + body
        )
        await writer.drain()
        status, *header_lines = (await reader.readuntil(b"\r\n\r\n")).split(b"\r\n")
        version, code, *_ = status.split(b" ")
        if version not in (b"HTTP/1.1", b"HTTP/1.0") or code != b"200":
            return 0
        headers = {}
        for row in header_lines:
            if row:
                key, value = row.split(b":", 1)
                headers[key.lower()] = value.strip()
        response = await _read_reply_body(reader, headers)
        if not response:
            return len(rows)
        partial = json.loads(response).get("partialSuccess", {})
        rejected = int(partial.get("rejectedSpans", 0))
        if not 0 <= rejected <= len(rows):
            raise ValueError("invalid OTLP rejection count")
        return len(rows) - rejected
    finally:
        writer.close()


class Bridge:
    """One loop owns the ingress socket, pending queue, and HTTP request."""

    def __init__(self, path, endpoint, *, max_pending=512, batch=32, http_timeout=.5, drain_timeout=2):
        self.path = Path(path)
        if not self.path.is_absolute() or "\0" in os.fspath(self.path) or len(os.fsencode(self.path)) > 107:
            raise ValueError("invalid local span socket path")
        directory = self.path.parent.stat()
        if (self.path.parent.resolve() != self.path.parent or not stat.S_ISDIR(directory.st_mode)
                or directory.st_uid != os.getuid() or stat.S_IMODE(directory.st_mode) & 0o077):
            raise ValueError("span socket directory must be private and owned")
        if not 1 <= batch <= min(max_pending, 128) or max_pending > 4096:
            raise ValueError("invalid span batching bounds")
        if any(not math.isfinite(t) or not 0 < t <= 10 for t in (http_timeout, drain_timeout)):
            raise ValueError("invalid trace delivery timeout")
        self.endpoint = _endpoint(endpoint)
        self.batch, self.http_timeout, self.drain_timeout = batch, http_timeout, drain_timeout
        self.max_pending = max_pending
        self._pending, self._ready = deque(), asyncio.Event()
        self._socket = self._sender = self._identity = None
        self._stopping = False
        self.counts = Counts()

    def _receive(self, burst):
        for _ in range(burst):
            try:
                data, _, flags, _ = self._socket.recvmsg(MAX_RECORD_BYTES)
            except BlockingIOError:
                return
            except OSError:
                return
            self.counts.received += 1
            try:
                if flags & socket.MSG_TRUNC:
                    raise ValueError("oversized span record")
                span = _read_record(data)
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                self.counts.invalid += 1
                continue
            if len(self._pending) == self.max_pending:
                self.counts.queue_full += 1
            else:
                self._pending.append(span)
                self._ready.set()

    async def _send(self):
        while not self._stopping or self._pending:
            await self._ready.wait()
            self._ready.clear()
            if not self._pending:
                continue
            if not self._stopping and len(self._pending) < self.batch:
                await asyncio.sleep(.01)
            rows = [self._pending.popleft() for _ in range(min(len(self._pending), self.batch))]
            if self._pending:
                self._ready.set()
            try:
                accepted = await asyncio.wait_for(_post(self.endpoint, rows), self.http_timeout)
            except asyncio.CancelledError:
                self.counts.drain_timeout += len(rows)
                raise
            except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError,
                    ValueError, TypeError, KeyError, AttributeError, RecursionError):
                accepted = 0
            self.counts.exported += accepted
            self.counts.export_failed += len(rows) - accepted

    async def start(self):
        if self._socket is not None or self._stopping:
            raise ValueError("bridge can be started once")
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            self._socket.setblocking(False)
            self._socket.bind(os.fspath(self.path))
            entry = self.path.lstat()
            self._identity = entry.st_dev, entry.st_ino
            self.path.chmod(0o600)
            asyncio.get_running_loop().add_reader(self._socket, self._receive, _READ_BURST)
            self._sender = asyncio.create_task(self._send())
        except BaseException:
            self._close_socket()
            raise

    def _close_socket(self):
        if self._socket is not None:
            asyncio.get_running_loop().remove_reader(self._socket)
            self._socket.close()
            self._socket = None
        if self._identity is not None:
            try:
                entry = self.path.lstat()
                if self._identity == (entry.st_dev, entry.st_ino) and stat.S_ISSOCK(entry.st_mode):
                    self.path.unlink()
            except FileNotFoundError:
                pass
            finally:
                self._identity = None

    async def close(self):
        if self._socket is not None:
            asyncio.get_running_loop().remove_reader(self._socket)
            self._receive(self.max_pending)
        self._close_socket()
        self._stopping = True
        self._ready.set()
        if self._sender is not None:
            try:
                await asyncio.wait_for(self._sender, self.drain_timeout)
            except TimeoutError:
                self.counts.drain_timeout += len(self._pending)
                self._pending.clear()
            finally:
                self._sender = None


async def _run(args):
    bridge = Bridge(args.socket, args.endpoint, max_pending=args.pending, batch=args.batch,
                    http_timeout=args.http_timeout, drain_timeout=args.drain_timeout)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        await bridge.start()
        print(json.dumps({"state": "ready"}), flush=True)
        await stop.wait()
    finally:
        await bridge.close()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)
    print(json.dumps({"state": "stopped", **asdict(bridge.counts)}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--pending", type=int, default=512)
    parser.add_argument("--batch", type=int, default=32)
    parser.add_argument("--http-timeout", type=float, default=.5)
    parser.add_argument("--drain-timeout", type=float, default=2)
    try:
        asyncio.run(_run(parser.parse_args()))
    except (OSError, ValueError) as error:
        print(json.dumps({"state": "failed", "error": type(error).__name__}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

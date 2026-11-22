"""Record authenticated server spans as bounded, nonblocking OTLP JSON datagrams."""
import json
import os
import re
import secrets
import socket
import time

from shared.runtime.trace_context import TraceParent

MAX_RECORD_BYTES = 4096
SCOPE = "arena.tracing"
SERVICES = frozenset(("gateway", "lobby", "auth", "room", "storage"))
_NAME = re.compile(r"[a-z][a-z0-9_.]{0,63}", re.ASCII)


class Span:
    """Own one terminal result on the same event loop as the RPC call."""

    __slots__ = ("_tracer", "_name", "_parent_id", "context", "_started", "_unix_start")

    def __init__(self, tracer, name, parent):
        self._tracer, self._name = tracer, name
        upstream = parent.value
        self._parent_id = upstream[36:52]
        span_id = secrets.token_hex(8)
        if span_id in ("0" * 16, self._parent_id):
            raise ValueError("invalid generated span ID")
        flags = int(upstream[53:55], 16) | 1
        self.context = TraceParent(f"{upstream[:36]}{span_id}-{flags:02x}")
        self._started, self._unix_start = time.monotonic_ns(), time.time_ns()

    def finish(self, error):
        """Submit a single final status without waiting for an exporter."""
        tracer = self._tracer
        if tracer is None:
            return
        self._tracer = None
        elapsed = max(0, time.monotonic_ns() - self._started)
        context = self.context.value
        tracer._emit({
            "traceId": context[3:35], "spanId": context[36:52],
            "parentSpanId": self._parent_id, "name": self._name, "kind": 2,
            "startTimeUnixNano": str(self._unix_start),
            "endTimeUnixNano": str(self._unix_start + elapsed),
            "status": {"code": 2 if error else 1}, "flags": int(context[53:55], 16),
        })


class Tracer:
    """One optional process socket shared by the owner's active RPC spans."""

    __slots__ = ("service", "_target", "_socket", "_resource", "sent", "dropped")

    def __init__(self, service, path):
        if service not in SERVICES:
            raise ValueError("invalid trace service")
        path = os.fspath(path)
        if (not isinstance(path, str) or not path.startswith("/")
                or len(os.fsencode(path)) > 107 or "\0" in path):
            raise ValueError("invalid span socket path")
        self.service, self._target = service, path
        self._resource = {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]}
        self.sent = self.dropped = 0
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self._socket.setblocking(False)

    def start_server(self, name, parent):
        if self._socket is None or not _NAME.fullmatch(name) or type(parent) is not TraceParent:
            return None
        try:
            return Span(self, name, parent)
        except (ValueError, OSError):
            self.dropped += 1
            return None

    def _emit(self, span):
        record = {"resourceSpans": [{
            "resource": self._resource,
            "scopeSpans": [{"scope": {"name": SCOPE}, "spans": [span]}],
        }]}
        encoded = json.dumps(record, separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n"
        try:
            if self._socket is not None and len(encoded) <= MAX_RECORD_BYTES and (
                    self._socket.sendto(encoded, self._target) == len(encoded)):
                self.sent += 1
                return
        except OSError:
            # No socket or queue failure changes the RPC's selected result.
            pass
        self.dropped += 1

    def close(self):
        if self._socket is not None:
            self._socket.close()
            self._socket = None


def configured_tracer(service, environment=None):
    """Construct a recorder only for an explicitly configured local socket."""
    if environment is None:
        environment = os.environ
    target = environment.get("ARENA_TRACE_SPAN_SOCKET")
    return Tracer(service, target) if target is not None else None

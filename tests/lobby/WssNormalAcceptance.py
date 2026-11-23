#!/usr/bin/env python3
"""Normal TLS/WebSocket upgrade and trace acceptance on the private six-process stack."""

import argparse
import base64
from collections import defaultdict
from contextlib import closing, contextmanager
from dataclasses import replace
import http.client
import json
import math
from pathlib import Path
import secrets
import signal
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import time

from V09Soak import ROOT, fixture_config, parse, read_slo, scalar, text
from JourneyProtocol import Bot, unsigned_field
from PublicProcessFixture import PublicProcessFixture, file_digest, require
from TcpServerIntegrationTest import reserve_port
from WebSocketIntegrationTest import read_frame, send_frame
from tools.runtime.ExportSpans import _read_record as read_span


ORIGIN = "https://localhost:3000"
FULL_SECONDS, FULL_CYCLES = 1800, 334
EDGE_CONFIG = ROOT / "deploy/nginx/arena.conf"


class TraceCollector:
    def __init__(self):
        self.stop = threading.Event()
        self.roles = defaultdict(set)
        self.gateway_matches = set()
        self.receiver = None
        self.thread = None
        self.error = None

    def bind(self, path):
        self.receiver = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.receiver.bind(str(path))
        self.receiver.settimeout(.1)
        self.thread = threading.Thread(target=self.receive, name="wss-traces")
        self.thread.start()

    def receive(self):
        try:
            while not self.stop.is_set():
                try:
                    role, span = read_span(self.receiver.recv(8192))
                except socket.timeout:
                    continue
                trace = span["traceId"]
                self.roles[trace].add(role)
                if role == "gateway" and span["name"].startswith("gateway.match."):
                    self.gateway_matches.add(trace)
        except (OSError, ValueError, KeyError) as error:
            self.error = type(error).__name__

    def close(self):
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=2)
            require(not self.thread.is_alive(), "trace collector did not stop")
        if self.receiver is not None:
            self.receiver.close()


class Fixture(PublicProcessFixture):
    max_run_limit_seconds = FULL_SECONDS + 180

    def __init__(self, config, collector):
        super().__init__(config)
        self.collector = collector

    def launcher_command(self):
        return (*super().launcher_command(), "--gateway-ws-origin", ORIGIN)

    def _launcher_environment(self):
        return super()._launcher_environment() | {
            "ARENA_TRACE_CONTEXT": "1", "ARENA_METRICS": "1",
            "ARENA_TRACE_SPAN_SOCKET": str(self.config.root / "socket" / "spans.sock"),
        }

    def _write_runtime(self):
        super()._write_runtime()
        self.collector.bind(self.config.root / "socket" / "spans.sock")


@contextmanager
def ingress(nginx, prefix, port, upstream):
    tls = prefix / "tls"
    tls.mkdir(mode=0o700)
    cert = tls / "fullchain.pem"
    key = tls / "privkey.pem"
    subprocess.run(("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                    "-keyout", str(key), "-out", str(cert)), check=True, timeout=10, capture_output=True)
    original = EDGE_CONFIG.read_text()
    require(original.count("listen 8443 ssl;") == original.count("server 127.0.0.1:8889;") == 1,
            "unexpected owned ingress endpoints")
    config = original.replace("listen 8443 ssl;", f"listen 127.0.0.1:{port} ssl;")
    config = config.replace("server 127.0.0.1:8889;", f"server 127.0.0.1:{upstream};")
    (prefix / "arena.conf").write_text(config)
    command = (str(nginx), "-p", str(prefix) + "/", "-c", "arena.conf", "-e", "stderr")
    subprocess.run((*command, "-t"), check=True, timeout=5, capture_output=True)
    with (prefix / "process.log").open("xb") as log:
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            yield ssl.create_default_context(cafile=str(cert))
        finally:
            if child.poll() is None:
                child.send_signal(signal.SIGQUIT)
            try:
                require(child.wait(timeout=10) == 0, "Nginx did not exit cleanly")
            finally:
                key.unlink(missing_ok=True)


class SecureBot(Bot):
    def __init__(self, port, tls, request_id, traceparent):
        self.ws = True
        self.closed = False
        self.request_id = 0
        raw = socket.create_connection(("127.0.0.1", port), timeout=5)
        try:
            self.socket = tls.wrap_socket(raw, server_hostname="localhost")
            key = base64.b64encode(secrets.token_bytes(16)).decode()
            self.socket.sendall((f"GET /ws HTTP/1.1\r\nHost: localhost:{port}\r\nOrigin: {ORIGIN}\r\n"
                                f"X-Request-ID: {request_id}\r\ntraceparent: {traceparent}\r\n"
                                "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                                f"Sec-WebSocket-Key: {key}\r\n\r\n").encode())
            with self.socket.makefile("rb", buffering=0) as stream:
                require(stream.readline().startswith(b"HTTP/1.1 101 "), "WSS upgrade failed")
                headers = http.client.parse_headers(stream)
            require(headers["X-Request-ID"] == request_id, "edge changed the upgrade request ID")
        except BaseException:
            getattr(self, "socket", raw).close()
            raise

    def finish(self):
        send_frame(self.socket, 8, struct.pack("!H", 1000))
        opcode, payload = read_frame(self.socket)
        require(opcode == 8 and payload[:2] == struct.pack("!H", 1000), "WSS close did not complete")


def edge_trace():
    return f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"


def p99(values):
    ordered = sorted(values)
    return ordered[math.ceil(.99 * len(ordered)) - 1]


def run_queries(fixture, tls, port, seconds, cycles, expected_edge):
    account = fixture.seed.accounts[0]
    payload = text(1, account.account_name.encode()) + text(2, fixture.seed.password.encode())
    latencies = []
    edge_latencies = []
    anchor = "window-anchor"
    expected_edge[anchor] = edge_trace()
    with closing(SecureBot(port, tls, anchor, expected_edge[anchor])) as client:
        reply = parse(client.rpc(10, payload, 11))
        require(scalar(reply, 1) == 1 and scalar(reply, 4) == account.player_id,
                "WSS session login did not authenticate expected identity")
        begin = time.monotonic()
        for index in range(cycles):
            time.sleep(max(0, begin + index * seconds / cycles - time.monotonic()))
            started = time.monotonic_ns()
            ticket = scalar(client.match_join(index + 1), 2)
            latencies.append((time.monotonic_ns() - started) / 1e6)
            require(ticket > 0, "WSS match join returned no ticket")
            started = time.monotonic_ns()
            require(scalar(client.match_status(ticket), 2) == ticket, "WSS query changed ticket identity")
            latencies.append((time.monotonic_ns() - started) / 1e6)
            started = time.monotonic_ns()
            cancelled = parse(scalar(parse(client.rpc(42, unsigned_field(1, ticket), 43)), 1))
            require(scalar(cancelled, 2) == ticket, "WSS cancel changed ticket identity")
            latencies.append((time.monotonic_ns() - started) / 1e6)
            request = f"window-probe-{index}"
            expected_edge[request] = edge_trace()
            started = time.monotonic_ns()
            with closing(SecureBot(port, tls, request, expected_edge[request])) as probe:
                edge_latencies.append((time.monotonic_ns() - started) / 1e6)
                probe.finish()
            if (index + 1) % 25 == 0:
                print(json.dumps({"cycles": index + 1, "seconds": time.monotonic() - begin}), flush=True)
        time.sleep(max(0, begin + seconds - time.monotonic()))
        elapsed = time.monotonic() - begin
        client.finish()
    return elapsed, latencies, edge_latencies


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("build-dir", "pg-bin", "output", "nginx"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--pg-share", type=Path)
    parser.add_argument("--pg-lib", type=Path)
    parser.add_argument("--seconds", type=int, default=FULL_SECONDS)
    parser.add_argument("--cycles", type=int, default=FULL_CYCLES)
    args = parser.parse_args()
    if not 5 <= args.seconds <= FULL_SECONDS or not 1 <= args.cycles <= min(args.seconds, FULL_CYCLES):
        parser.error("outside normal WSS test duration or cadence")
    for key in ("build_dir", "pg_bin", "pg_share", "pg_lib", "nginx"):
        value = getattr(args, key)
        if value is not None:
            setattr(args, key, value.resolve(strict=True))
    args.output.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="wss-", dir=args.output.resolve()))
    print(json.dumps({"report": str(output / "report.json")}), flush=True)
    config = fixture_config(args, output)
    config = replace(config, source_pins=dict(config.source_pins) | {
        str(path.relative_to(ROOT)): file_digest(path)
        for path in (EDGE_CONFIG, Path(__file__).resolve(), ROOT / "tools/runtime/ExportSpans.py")
    }, capacity_environment=dict(config.capacity_environment) | {"ARENA_AUTH_JWT_LIFETIME_SECONDS": "3600"})
    port = reserve_port()
    require(port not in config.ports.values(), "ingress cannot overlap fixture endpoints")
    collector = TraceCollector()
    fixture = Fixture(config, collector)
    expected_edge = {}
    metrics = {}
    try:
        with fixture:
            with ingress(args.nginx, output, port, config.ports["gateway-ws"]) as tls:
                fixture._until(lambda: tcp_ready(port), 5, "owned TLS listener")
                elapsed, business, upgrade = run_queries(fixture, tls, port, args.seconds,
                                                          args.cycles, expected_edge)
            metrics = {role: read_slo(config.ports[role + "-health"]) for role in ("gateway", "lobby")}
    finally:
        collector.close()
    require(collector.error is None, "trace collector failed")
    trace_pairs = sum("lobby" in collector.roles[trace] for trace in collector.gateway_matches)
    require(len(collector.gateway_matches) <= len(business) and
            trace_pairs * 1000 >= len(business) * 999, "invalid Gateway to Lobby trace propagation")
    rows = [json.loads(line) for line in (output / "arena-access.jsonl").read_text().splitlines()]
    upgrades = [row for row in rows if row["status"] == 101]
    accepted = {row["request_id"]: row for row in upgrades}
    require(len(upgrades) == len(accepted), "duplicated upgrade request ID")
    require({identity: row["traceparent"] for identity, row in accepted.items()} == expected_edge,
            "edge did not preserve the expected upgrade IDs and trace headers")
    upstream = [1000 * float(row["upstream_header_time"])
                for identity, row in accepted.items() if identity != "window-anchor"]
    report = {"source_commit": config.source_commit, "elapsed_seconds": elapsed,
              "full_endurance": args.seconds == FULL_SECONDS and len(business) >= 1000,
              "business_request_id_matches": len(business), "same_trace_gateway_lobby": trace_pairs,
              "upgrade_id_matches": len(accepted), "client_business_p99_ms": p99(business),
              "client_upgrade_p99_ms": p99(upgrade), "upstream_upgrade_p99_ms": p99(upstream),
              "metrics": metrics, "graceful_service_exits": len(fixture.roles)}
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key != "metrics"}))


def tcp_ready(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=.25):
            return True
    except OSError:
        return False


if __name__ == "__main__":
    main()

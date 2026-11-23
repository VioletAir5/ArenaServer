#!/usr/bin/env python3
"""Run the real service stack with two default Room worker processes against an explicitly configured existing PG.

No database, migration, account, credential, or runtime manifest is generated.
Only the supervisor lifecycle is written to stdout; child output stays private.
"""
import argparse
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass, field
import errno
import fcntl
import json
import math
import os
import random
import re
from pathlib import Path
import select
import signal
import socket
import stat
import subprocess
import sys
import time


ROLES = ("storage", "auth", "lobby", "gateway")
TOKENS = ("ARENA_STORAGE_AUTH_TOKEN", "ARENA_STORAGE_LOBBY_TOKEN",
          "ARENA_AUTH_TOKEN", "ARENA_LOBBY_TOKEN", "ARENA_ROOM_TOKEN")
MAX_HEALTH_HEADER = 4096
MAX_HEALTH_BODY = 16384
MAX_PATH = 4096
RESTART_LIMIT = 5
RESTART_WINDOW_SECONDS = 60.0
INPUT_MUX_PORT = "ARENA_LOBBY_INPUT_MUX_PORT"
INPUT_MUX_WINDOW = "ARENA_LOBBY_INPUT_MUX_WINDOW"
INPUT_MUX_RESULT_WINDOW = "ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW"
INPUT_MUX_MAX_WINDOW = 1024
INPUT_MUX_MAX_RESULT_WINDOW = INPUT_MUX_MAX_WINDOW - 1
GATEWAY_ROOM_INPUT_LOG_AGGREGATE = "ARENA_GATEWAY_ROOM_INPUT_LOG_AGGREGATE"
STRUCTURED_LOG_SOCKET = "ARENA_STRUCTURED_LOG_SOCKET"
METRICS = "ARENA_METRICS"
TRACE_CONTEXT = "ARENA_TRACE_CONTEXT"
TRACE_SPAN_SOCKET = "ARENA_TRACE_SPAN_SOCKET"
STRUCTURED_LOG_PLAYER_KEY = "ARENA_STRUCTURED_LOG_PLAYER_KEY"
LOBBY_GM_PORT = "ARENA_LOBBY_GM_PORT"
LOBBY_GM_TOKENS = ("ARENA_LOBBY_GM_OPERATOR_TOKEN", "ARENA_LOBBY_GM_APPROVER_TOKEN")
NUMERIC_ENV = {
    "gateway": {"ARENA_GATEWAY_LOOPBACK_ONLY": 1,
                "ARENA_MAX_CONNECTIONS": 65536,
                "ARENA_MAX_PENDING_REQUESTS": 1024,
                "ARENA_MAX_CONNECTIONS_PER_IP": 65536,
                "ARENA_LOBBY_MAX_INFLIGHT": 1024,
                "ARENA_LOBBY_TIMEOUT_MS": 1000,
                "ARENA_GATEWAY_LOBBY_MAX_INFLIGHT": 1024,
                INPUT_MUX_WINDOW: INPUT_MUX_MAX_WINDOW,
                INPUT_MUX_RESULT_WINDOW: INPUT_MUX_MAX_RESULT_WINDOW,
                GATEWAY_ROOM_INPUT_LOG_AGGREGATE: 1,
                "ARENA_LOBBY_RPC_IDLE_CONNECTIONS": 1024,
                "ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS": 64,
                "ARENA_LOBBY_PROBE_IDLE_CONNECTIONS": 1,
                "ARENA_LOBBY_RPC_IDLE_TIMEOUT_MS": 1000,
                "ARENA_LOBBY_HEARTBEAT_MAX_INFLIGHT": 64,
                "ARENA_LOBBY_HEARTBEAT_INTERVAL_MS": 1000,
                "ARENA_LOBBY_HEARTBEAT_TIMEOUT_MS": 1000,
                "ARENA_PACKET_RATE_CAPACITY": 1000000,
                "ARENA_PACKET_RATE_PER_SECOND": 1000000},
    "auth": {"ARENA_AUTH_WORKERS": 16, "ARENA_AUTH_MAX_QUEUED": 4096,
             "ARENA_AUTH_MAX_INFLIGHT": 1024,
             "ARENA_AUTH_JWT_LIFETIME_SECONDS": 24 * 60 * 60},
    "lobby": {"ARENA_LOBBY_MAX_PLAYERS": 100000, "ARENA_MAX_ROOMS": 10000,
              "ARENA_LOBBY_MAX_PEERS": 4096,
               "ARENA_LOBBY_RPC_CONNECTION_REUSE": 1,
               "ARENA_ROOM_RPC_IDLE_CONNECTIONS": 4096,
               "ARENA_ROOM_RPC_IDLE_TIMEOUT_MS": 1000,
              "ARENA_DISCONNECT_GRACE_MS": 3600000,
              "ARENA_ROOM_MOVEMENT_PERCENT": 100,
              "ARENA_ROOM_DASH_PERCENT": 100,
              "ARENA_BATTLE_TICKS": 1000000,
              "ARENA_READY_TIMEOUT_TICKS": 1000000,
              "ARENA_LOBBY_MAX_INFLIGHT": 1024,
              "ARENA_TRANSPORT_LEASE_MS": 30000,
              "ARENA_LOBBY_ROOM_COMMANDS": 65536,
              "ARENA_LOBBY_COORDINATOR_BATCH": 4096,
              "ARENA_LOBBY_COORDINATOR_DATA_BYTES": 1024 * 1024 * 1024},
    "storage": {},
    "room": {"ARENA_ROOM_MAX_INFLIGHT": 256, "ARENA_ROOM_MAX_ROOMS": 16384,
              "ARENA_ROOM_RPC_CONNECTION_REUSE": 1,
             "ARENA_ROOM_MAX_STAGES": 16384, "ARENA_ROOM_MAX_CACHE_BYTES": 16 * 1024 * 1024,
             "ARENA_ROOM_COMPUTE_THREADS": 32, "ARENA_ROOM_MAX_ROOM_JOBS": 256,
             "ARENA_ROOM_MAX_PENDING_BYTES": 16 * 1024 * 1024,
             "ARENA_ROOM_MAX_ROOM_PENDING_BYTES": 16 * 1024 * 1024,
             "ARENA_ROOM_MAX_PENDING_OPERATIONS": 65536,
             "ARENA_ROOM_MAX_ROOM_PENDING_OPERATIONS": 65536,
             "ARENA_ROOM_MESSAGE_BUDGET": 257},
}
NUMERIC_MINIMUMS = {"ARENA_GATEWAY_LOOPBACK_ONLY": 0,
                    "ARENA_ROOM_COMPUTE_THREADS": 2,
                    "ARENA_ROOM_MOVEMENT_PERCENT": 0,
                    "ARENA_ROOM_DASH_PERCENT": 0,
                    GATEWAY_ROOM_INPUT_LOG_AGGREGATE: 0,
                    "ARENA_LOBBY_RPC_IDLE_CONNECTIONS": 0,
                    "ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS": 0,
                    "ARENA_LOBBY_PROBE_IDLE_CONNECTIONS": 0,
                    "ARENA_LOBBY_RPC_CONNECTION_REUSE": 0,
                    "ARENA_ROOM_RPC_IDLE_CONNECTIONS": 0,
                    "ARENA_ROOM_RPC_CONNECTION_REUSE": 0}
WORKER_PROFILE_FIELDS = {
    "maxInflight": "ARENA_ROOM_MAX_INFLIGHT",
    "computeThreads": "ARENA_ROOM_COMPUTE_THREADS",
    "maxPendingBytes": "ARENA_ROOM_MAX_PENDING_BYTES",
    "maxPendingOperations": "ARENA_ROOM_MAX_PENDING_OPERATIONS",
    "maxRoomJobs": "ARENA_ROOM_MAX_ROOM_JOBS",
    "maxRoomPendingBytes": "ARENA_ROOM_MAX_ROOM_PENDING_BYTES",
    "maxRoomPendingOperations": "ARENA_ROOM_MAX_ROOM_PENDING_OPERATIONS",
    "messageBudget": "ARENA_ROOM_MESSAGE_BUDGET",
}
OBSERVATION_ENV = ("ARENA_NORMAL_ACK_CAPTURE", "ARENA_NORMAL_ACK_OPERATIONS_PORT",
                   "ARENA_NORMAL_ACK_REPORT_DIR", "ARENA_NORMAL_ACK_RUN_NONCE",
                   "ARENA_NORMAL_ACK_SOURCE_PIN")


class ConfigurationError(Exception):
    """A safe diagnostic containing configuration names, never their values."""


class StackFailure(Exception):
    """An initial child exit, readiness deadline, or lifecycle failure."""


class StopRequested(Exception):
    """An operator signal interrupted startup."""


def bounded_int(text, maximum, name, minimum=1):
    if not isinstance(text, str) or not text.isascii() or not text.isdecimal():
        raise ConfigurationError("invalid " + name)
    if len(text) > 10 or not minimum <= int(text) <= maximum:
        raise ConfigurationError("invalid " + name)
    return int(text)


def absolute_path(value, name, *, file=False, executable=False, preserve_link=False):
    """Validate bounded paths before any process is admitted."""
    raw = os.fspath(value)
    if not raw or len(os.fsencode(raw)) > MAX_PATH or any(ord(c) < 32 for c in raw):
        raise ConfigurationError("invalid " + name)
    path = Path(raw)
    if not path.is_absolute():
        raise ConfigurationError(name + " must be absolute")
    path = Path(os.path.abspath(path)) if preserve_link else path.resolve()
    if file and (not path.is_file() or not os.access(path, os.R_OK)):
        raise ConfigurationError("unreadable " + name)
    if executable and not os.access(path, os.X_OK):
        raise ConfigurationError("non-executable " + name)
    return path


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def runtime_file(value, role):
    if value is None:
        return None
    path = absolute_path(value, role + " runtime file", file=True)
    if not 0 < path.stat().st_size <= 1024 * 1024:
        raise ConfigurationError("invalid " + role + " runtime file size")
    try:
        with path.open("rb") as stream:
            data = stream.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024 or not isinstance(
                json.loads(data, object_pairs_hook=unique_object), dict):
            raise ValueError()
    except (ValueError, UnicodeError, RecursionError):
        raise ConfigurationError("invalid " + role + " runtime JSON") from None
    return path


def secret(environment, name, maximum=256):
    value = environment.get(name)
    if not isinstance(value, str) or not 32 <= len(value.encode()) <= maximum:
        raise ConfigurationError("missing or invalid " + name)
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ConfigurationError("invalid " + name)
    return value


def observation_environment(environment, ports, credentials):
    """Validate the opt-in private listener before any child or port probe."""
    capture_name, port_name, directory_name, nonce_name, source_name = OBSERVATION_ENV
    capture = environment.get(capture_name, "0")
    if not bounded_int(capture, 1, capture_name, minimum=0):
        # Match the application: unused private settings are ignored when off.
        return {capture_name: capture} if capture_name in environment else {}
    if "ARENA_OPERATIONS_TOKEN" not in credentials:
        raise ConfigurationError("missing or invalid ARENA_OPERATIONS_TOKEN")
    port = bounded_int(environment.get(port_name), 65535, port_name)
    if port in ports:
        raise ConfigurationError("private observation port must not overlap listeners")
    directory = environment.get(directory_name)
    try:
        valid = isinstance(directory, str) and bool(directory) and \
            len(os.fsencode(directory)) <= MAX_PATH and \
            not any(ord(c) < 32 or ord(c) == 127 for c in directory)
        if valid:
            path = Path(directory)
            info = path.lstat()
            valid = path.is_absolute() and str(path.resolve(strict=True)) == directory and \
                not directory.endswith("/") and stat.S_ISDIR(info.st_mode) and \
                info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700
    except (OSError, RuntimeError, ValueError, UnicodeError):
        valid = False
    if not valid:
        raise ConfigurationError("invalid " + directory_name)
    for name, length in ((nonce_name, 32), (source_name, 64)):
        value = environment.get(name)
        if not isinstance(value, str) or len(value) != length or \
                any(c not in "0123456789abcdef" for c in value) or not value.strip("0"):
            raise ConfigurationError("invalid " + name)
    return {name: environment[name] for name in OBSERVATION_ENV}


@dataclass(frozen=True)
class ChildSpec:
    role: str  # Physical process name and lifetime restart-budget key.
    service: str  # Logical RPC/health target service.
    node_id: str
    command: tuple
    environment: dict = field(repr=False)
    health_port: int
    reloadable: bool


@dataclass(frozen=True)
class Settings:
    repo: Path
    state: Path
    logs: Path
    specs: tuple = field(repr=False)
    ports: tuple
    startup_timeout: float
    stop_timeout: float
    probe_timeout: float
    kill_timeout: float
    restart_attempts: int
    restart_backoff_base: float
    restart_backoff_max: float


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo-root", "build-dir", "python", "state-dir", "log-dir"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--descriptor", type=Path,
                        help="defaults to BUILD/shared/generated/rpc.desc")
    defaults = {"storage": 7105, "auth": 7101, "lobby": 7102,
                "gateway": 8888, "gateway-ws": 8889}
    for name, port in defaults.items():
        parser.add_argument("--" + name + "-port", default=str(port))
    for role, port in zip(ROLES, (17105, 17101, 17102, 18888)):
        parser.add_argument("--" + role + "-health-port", default=str(port))
        parser.add_argument("--" + role + "-runtime-config", type=Path)
    parser.add_argument("--gateway-ws-origin",
                        help="exact HTTP(S) browser Origin for WebSocket upgrades")
    parser.add_argument("--room-bin", type=Path,
                        help="defaults to BUILD/services/room/worker/ArenaRoom")
    parser.add_argument("--room-node", action="append", default=[], metavar="NODE_ID:PORT",
                        help="1..16 Room nodes; default room-a:7103 and room-b:7104")
    parser.add_argument("--room-health-port", action="append", default=[], metavar="NODE_ID:PORT",
                        help="per-node health port; defaults to its RPC port plus 10000")
    parser.add_argument("--room-runtime-config", type=Path)
    parser.add_argument("--storage-workers", default="4")
    parser.add_argument("--startup-timeout", type=float, default=15.0,
                        help="per-service readiness budget, at most 120 seconds")
    parser.add_argument("--stop-timeout", type=float, default=10.0,
                        help="per-child graceful shutdown budget, at most 30 seconds")
    parser.add_argument("--probe-timeout", type=float, default=.25,
                        help="whole HTTP request deadline, at most one second")
    parser.add_argument("--kill-timeout", type=float, default=2.0,
                        help="per-child post-SIGKILL join budget, at most five seconds")
    parser.add_argument("--restart-attempts", default="3",
                        help="lifetime restart budget per role after stack readiness, 0..1000")
    parser.add_argument("--restart-backoff-base", type=float, default=.1)
    parser.add_argument("--restart-backoff-max", type=float, default=2.0,
                        help="full-jitter exponential backoff ceiling, at most 30 seconds")
    return parser.parse_args(argv)


def room_nodes(args):
    """Parse bounded physical node identities independently of logical Room."""
    requested = args.room_node or ["room-a:7103", "room-b:7104"]
    if not 1 <= len(requested) <= 16 or len(args.room_health_port) > 16:
        raise ConfigurationError("Room node count must be between one and sixteen")
    def pair(text):
        name, separator, port = text.rpartition(":")
        if not separator or not name or len(name) > 64 or name in (*ROLES, "gateway-ws", "supervisor", ".", "..") or \
                not all(c.isascii() and (c.isalnum() or c in "-_.") for c in name):
            raise ConfigurationError("invalid Room node identity")
        return name, bounded_int(port, 65535, "Room node port")
    nodes = dict()
    for text in requested:
        name, port = pair(text)
        if name in nodes:
            raise ConfigurationError("duplicate Room node identity")
        nodes[name] = port
    health = dict()
    for text in args.room_health_port:
        name, port = pair(text)
        if name not in nodes or name in health:
            raise ConfigurationError("unknown or duplicate Room health identity")
        health[name] = port
    for name, port in nodes.items():
        if name not in health:
            if port > 55535:
                raise ConfigurationError("high Room RPC ports require explicit health ports")
            health[name] = port + 10000
    return nodes, health


def worker_profiles(text, nodes):
    """Validate the C++ capacity grammar while retaining the exact operator JSON."""
    name = "ARENA_ROOM_WORKER_PROFILES"
    try:
        if not isinstance(text, str) or not 0 < len(text.encode()) <= 65536:
            raise ValueError()
        profiles = json.loads(text, object_pairs_hook=unique_object)
        if not isinstance(profiles, list) or not 1 <= len(profiles) <= 128:
            raise ValueError()
        names, inflight = set(), 0
        for row in profiles:
            if not isinstance(row, dict) or set(row) != {"nodeId", *WORKER_PROFILE_FIELDS}:
                raise ValueError()
            node = row["nodeId"]
            if not isinstance(node, str) or not 1 <= len(node) <= 64 or \
                    not "a" <= node[0] <= "z" or \
                    any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for c in node) or \
                    node in names:
                raise ValueError()
            names.add(node)
            for field, setting in WORKER_PROFILE_FIELDS.items():
                value = row[field]
                if type(value) not in (int, float) or \
                        not NUMERIC_MINIMUMS.get(setting, 1) <= value <= NUMERIC_ENV["room"][setting] or \
                        value != int(value):
                    raise ValueError()
            inflight += int(row["maxInflight"])
        if inflight > 4096 or names != set(nodes):
            raise ValueError()
    except (ValueError, TypeError, UnicodeError, OverflowError, RecursionError):
        raise ConfigurationError("invalid " + name) from None
    return text


def configuration(args, environment):
    """Build explicit role-scoped environments without ambient secret inheritance."""
    if not sys.platform.startswith("linux"):
        raise ConfigurationError("the supervisor requires Linux process signals")
    for name, maximum in (("startup_timeout", 120), ("stop_timeout", 30),
                          ("probe_timeout", 1), ("kill_timeout", 5)):
        value = getattr(args, name)
        if not math.isfinite(value) or not .05 <= value <= maximum:
            raise ConfigurationError("invalid " + name)
    attempts = bounded_int(args.restart_attempts, 1000, "restart attempts", minimum=0)
    if not math.isfinite(args.restart_backoff_base) or \
            not math.isfinite(args.restart_backoff_max) or \
            not .01 <= args.restart_backoff_base <= 5 or \
            not args.restart_backoff_base <= args.restart_backoff_max <= 30:
        raise ConfigurationError("invalid restart backoff")
    repo = absolute_path(args.repo_root, "repo root")
    build = absolute_path(args.build_dir, "build directory")
    if not repo.is_dir() or not build.is_dir():
        raise ConfigurationError("missing repo or build directory")
    # Resolving a virtualenv Python symlink would discard its package environment.
    python = absolute_path(args.python, "Python executable", file=True, executable=True,
                           preserve_link=True)
    storage_module = repo / "services/storage/server.py"
    if not storage_module.is_file():
        storage_module = storage_module.with_suffix(".pyc")
    absolute_path(storage_module, "Storage module", file=True)
    descriptor = absolute_path(args.descriptor or build / "shared/generated/rpc.desc",
                               "RPC descriptor", file=True)
    if not 0 < descriptor.stat().st_size <= 4 * 1024 * 1024:
        raise ConfigurationError("invalid RPC descriptor size")
    binaries = {"auth": build / "services/auth/ArenaAuth",
                "lobby": build / "services/lobby/ArenaLobby",
                "gateway": build / "services/gateway/app/ArenaServer",
                "room": args.room_bin or build / "services/room/worker/ArenaRoom"}
    binaries = {role: absolute_path(path, role + " executable", file=True, executable=True)
                for role, path in binaries.items()}
    state = absolute_path(args.state_dir, "state directory")
    logs = absolute_path(args.log_dir, "log directory")
    if state == logs:
        raise ConfigurationError("state and log directories must differ")
    ports = {role: bounded_int(getattr(args, role.replace("-", "_") + "_port"),
                               65535, role + " port")
             for role in (*ROLES, "gateway-ws")}
    health = {role: bounded_int(getattr(args, role + "_health_port"),
                                65535, role + " health port") for role in ROLES}
    nodes, room_health = room_nodes(args)
    ports.update(nodes)
    health.update(room_health)
    all_ports = (*ports.values(), *health.values())
    if len(set(all_ports)) != len(all_ports):
        raise ConfigurationError("listener ports must not overlap")
    if GATEWAY_ROOM_INPUT_LOG_AGGREGATE in environment and \
            environment[GATEWAY_ROOM_INPUT_LOG_AGGREGATE] not in ("0", "1"):
        raise ConfigurationError("invalid " + GATEWAY_ROOM_INPUT_LOG_AGGREGATE)
    input_mux = {}
    mux_window = 0
    if INPUT_MUX_PORT in environment:
        mux_port = bounded_int(environment[INPUT_MUX_PORT], 65535, INPUT_MUX_PORT)
        mux_window = bounded_int(environment.get(INPUT_MUX_WINDOW, "16"),
                                 INPUT_MUX_MAX_WINDOW, INPUT_MUX_WINDOW)
        if mux_port in all_ports:
            raise ConfigurationError("RoomInput mux port must not overlap listeners")
        all_ports = (*all_ports, mux_port)
        input_mux = {INPUT_MUX_PORT: str(mux_port), INPUT_MUX_WINDOW: str(mux_window)}
        if INPUT_MUX_RESULT_WINDOW in environment:
            result_window = bounded_int(environment[INPUT_MUX_RESULT_WINDOW], INPUT_MUX_MAX_RESULT_WINDOW,
                                        INPUT_MUX_RESULT_WINDOW)
            if result_window >= mux_window:
                raise ConfigurationError("RoomInput result window must fit the private window")
            input_mux[INPUT_MUX_RESULT_WINDOW] = str(result_window)
    elif INPUT_MUX_WINDOW in environment or INPUT_MUX_RESULT_WINDOW in environment:
        raise ConfigurationError("RoomInput windows require " + INPUT_MUX_PORT)
    workers = bounded_int(args.storage_workers, 16, "storage workers")
    websocket_origin = args.gateway_ws_origin
    if websocket_origin is not None and (
            len(websocket_origin) > 255
            or not websocket_origin.isascii()
            or not re.fullmatch(r"https?://[^/?#@\x00-\x20\x7f]+", websocket_origin)):
        raise ConfigurationError("invalid gateway WebSocket Origin")
    credentials = {name: secret(environment, name) for name in TOKENS}
    credentials["ARENA_JWT_KEY"] = secret(environment, "ARENA_JWT_KEY", 4096)
    if "ARENA_OPERATIONS_TOKEN" in environment:
        credentials["ARENA_OPERATIONS_TOKEN"] = secret(environment, "ARENA_OPERATIONS_TOKEN")
    gm = {}
    if LOBBY_GM_PORT in environment:
        port = bounded_int(environment[LOBBY_GM_PORT], 65535, LOBBY_GM_PORT)
        if port in all_ports:
            raise ConfigurationError("Lobby GM port must not overlap listeners")
        all_ports = (*all_ports, port)
        gm[LOBBY_GM_PORT] = str(port)
        for name in LOBBY_GM_TOKENS:
            gm[name] = credentials[name] = secret(environment, name)
    elif any(name in environment for name in LOBBY_GM_TOKENS):
        raise ConfigurationError("Lobby GM credentials require " + LOBBY_GM_PORT)
    if len(set(credentials.values())) != len(credentials):
        raise ConfigurationError("role credentials and signer key must differ")
    observation = observation_environment(environment, all_ports, credentials)
    metrics = environment.get(METRICS, "0")
    if metrics not in ("0", "1"):
        raise ConfigurationError("invalid " + METRICS)
    trace_context = environment.get(TRACE_CONTEXT, "0")
    if trace_context not in ("0", "1"):
        raise ConfigurationError("invalid " + TRACE_CONTEXT)
    span_socket = None
    if TRACE_SPAN_SOCKET in environment:
        span_socket = str(absolute_path(environment[TRACE_SPAN_SOCKET], TRACE_SPAN_SOCKET))
        if len(os.fsencode(span_socket)) > 107:
            raise ConfigurationError("invalid " + TRACE_SPAN_SOCKET)
    log_socket = log_player_key = None
    if STRUCTURED_LOG_SOCKET in environment:
        log_socket = str(absolute_path(environment[STRUCTURED_LOG_SOCKET], STRUCTURED_LOG_SOCKET))
        if len(os.fsencode(log_socket)) > 107 or log_socket == span_socket:
            raise ConfigurationError("invalid " + STRUCTURED_LOG_SOCKET)
        if STRUCTURED_LOG_PLAYER_KEY in environment:
            log_player_key = environment[STRUCTURED_LOG_PLAYER_KEY]
            if (not 64 <= len(log_player_key) <= 128 or len(log_player_key) % 2 or
                    any(c not in "0123456789abcdefABCDEF" for c in log_player_key)):
                raise ConfigurationError("invalid " + STRUCTURED_LOG_PLAYER_KEY)
    if bounded_int(observation.get("ARENA_NORMAL_ACK_CAPTURE", "0"), 1,
                   "ARENA_NORMAL_ACK_CAPTURE", minimum=0):
        all_ports = (*all_ports, int(observation["ARENA_NORMAL_ACK_OPERATIONS_PORT"]))
    pg = {}
    for name in ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER"):
        value = environment.get(name)
        if not value or len(value.encode()) > 1024 or any(ord(c) < 32 for c in value):
            raise ConfigurationError("missing or invalid " + name)
        pg[name] = value
    bounded_int(pg["PGPORT"], 65535, "PGPORT")
    if "PGPASSWORD" in environment:
        value = environment["PGPASSWORD"]
        if not value or len(value.encode()) > 4096 or "\0" in value:
            raise ConfigurationError("invalid PGPASSWORD")
        pg["PGPASSWORD"] = value
    if "PGPASSFILE" in environment:
        path = absolute_path(environment["PGPASSFILE"], "PGPASSFILE", file=True)
        mode = path.stat()
        if mode.st_uid != os.geteuid() or stat.S_IMODE(mode.st_mode) & 0o077:
            raise ConfigurationError("PGPASSFILE must be private and owned")
        pg["PGPASSFILE"] = str(path)
    if "PGSSLMODE" in environment:
        value = environment["PGSSLMODE"]
        if value not in ("disable", "allow", "prefer", "require", "verify-ca", "verify-full"):
            raise ConfigurationError("invalid PGSSLMODE")
        pg["PGSSLMODE"] = value
    profiles = worker_profiles(environment["ARENA_ROOM_WORKER_PROFILES"], nodes) \
        if "ARENA_ROOM_WORKER_PROFILES" in environment else None
    # These are relative capacity checks, not injected child defaults.
    outbound_name = "ARENA_GATEWAY_LOBBY_MAX_INFLIGHT" if \
        "ARENA_GATEWAY_LOBBY_MAX_INFLIGHT" in environment else "ARENA_LOBBY_MAX_INFLIGHT"
    outbound = bounded_int(environment.get(outbound_name, "64"), 1024, outbound_name)
    if input_mux:
        lobby_active = bounded_int(environment.get("ARENA_LOBBY_MAX_INFLIGHT", "128"),
                                   1024, "ARENA_LOBBY_MAX_INFLIGHT")
        if INPUT_MUX_RESULT_WINDOW not in input_mux:
            lobby_active += 1
        lobby_peers = bounded_int(environment.get("ARENA_LOBBY_MAX_PEERS", "64"),
                                  4096, "ARENA_LOBBY_MAX_PEERS")
        if mux_window >= min(outbound, lobby_active) or lobby_peers < 2:
            raise ConfigurationError("RoomInput mux exceeds the existing RPC budget")
    heartbeat = bounded_int(environment.get("ARENA_LOBBY_HEARTBEAT_MAX_INFLIGHT", "1"),
                            64, "ARENA_LOBBY_HEARTBEAT_MAX_INFLIGHT")
    for name, maximum, capacity in (
            ("ARENA_LOBBY_RPC_IDLE_CONNECTIONS", 1024, outbound - mux_window),
            ("ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS", 64, heartbeat),
            ("ARENA_ROOM_RPC_IDLE_CONNECTIONS", 4096,
             sum(row["maxInflight"] for row in json.loads(profiles)) if profiles else 256)):
        if bounded_int(environment.get(name, "0"), maximum, name, minimum=0) > capacity:
            raise ConfigurationError("invalid " + name)
    # Deliberately exclude HOME, LD_PRELOAD, PYTHONPATH, PGSERVICE, PGOPTIONS,
    # legacy account credentials, clock injection, and all ambient ARENA_*.
    base = {name: environment[name] for name in ("PATH", "LANG", "LC_ALL", "TZ")
            if name in environment}
    base.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
    specs = []
    for role in ("storage", "auth", *nodes, "lobby", "gateway"):
        service = "room" if role in nodes else role
        runtime = runtime_file(getattr(args, service + "_runtime_config"), role)
        child = dict(base, ARENA_NODE_ID=role, ARENA_HEALTH_PORT=str(health[role]))
        if metrics == "1":
            child[METRICS] = metrics
        if trace_context == "1" and service == "gateway":
            child[TRACE_CONTEXT] = trace_context
        if span_socket is not None:
            child[TRACE_SPAN_SOCKET] = span_socket
        if log_socket is not None:
            child[STRUCTURED_LOG_SOCKET] = log_socket
            if log_player_key is not None and service in ("auth", "lobby"):
                child[STRUCTURED_LOG_PLAYER_KEY] = log_player_key
        if runtime is not None:
            child["ARENA_RUNTIME_CONFIG"] = str(runtime)
        for name, maximum in NUMERIC_ENV[service].items():
            if name in environment:
                bounded_int(environment[name], maximum, name,
                            minimum=NUMERIC_MINIMUMS.get(name, 1))
                child[name] = environment[name]
        if service in ("gateway", "lobby"):
            child.update(input_mux)
        if role == "storage":
            child.update(pg)
            child["ARENA_STORAGE_CALLER_TOKENS"] = json.dumps({
                "auth": credentials["ARENA_STORAGE_AUTH_TOKEN"],
                "lobby": credentials["ARENA_STORAGE_LOBBY_TOKEN"]}, separators=(",", ":"))
            command = (str(python), "-m", "services.storage.server", "--descriptor",
                       str(descriptor), "--port", str(ports[role]), "--workers", str(workers))
        elif role == "auth":
            child.update(ARENA_AUTH_PORT=str(ports[role]),
                         ARENA_STORAGE_PORT=str(ports["storage"]),
                         ARENA_AUTH_TOKEN=credentials["ARENA_AUTH_TOKEN"],
                         ARENA_STORAGE_AUTH_TOKEN=credentials["ARENA_STORAGE_AUTH_TOKEN"],
                         ARENA_JWT_KEY=credentials["ARENA_JWT_KEY"])
            command = (str(binaries[role]),)
        elif service == "room":
            child.update(ARENA_ROOM_PORT=str(ports[role]),
                         ARENA_ROOM_STATE_DIR=str(state / role),
                         ARENA_ROOM_TOKEN=credentials["ARENA_ROOM_TOKEN"])
            command = (str(binaries["room"]),)
        elif role == "lobby":
            child.update(observation)
            child.update(gm)
            child.update(ARENA_LOBBY_PORT=str(ports[role]),
                         ARENA_AUTH_PORT=str(ports["auth"]),
                         ARENA_STORAGE_PORT=str(ports["storage"]),
                         ARENA_AUTH_TOKEN=credentials["ARENA_AUTH_TOKEN"],
                         ARENA_LOBBY_TOKEN=credentials["ARENA_LOBBY_TOKEN"],
                         ARENA_STORAGE_LOBBY_TOKEN=credentials["ARENA_STORAGE_LOBBY_TOKEN"],
                         ARENA_LOBBY_STATE_DIR=str(state / "lobby"),
                         ARENA_ROOM_TOKEN=credentials["ARENA_ROOM_TOKEN"],
                         ARENA_ROOM_NODES=json.dumps([
                             {"nodeId": node, "host": "127.0.0.1", "port": port}
                             for node, port in nodes.items()], separators=(",", ":")))
            if profiles is not None:
                child["ARENA_ROOM_WORKER_PROFILES"] = profiles
            if "ARENA_OPERATIONS_TOKEN" in credentials:
                child["ARENA_OPERATIONS_TOKEN"] = credentials["ARENA_OPERATIONS_TOKEN"]
            command = (str(binaries[role]),)
        else:
            child.update(ARENA_TCP_PORT=str(ports[role]),
                         ARENA_WS_PORT=str(ports["gateway-ws"]),
                         ARENA_LOBBY_PORT=str(ports["lobby"]),
                         ARENA_LOBBY_TOKEN=credentials["ARENA_LOBBY_TOKEN"])
            command = (str(binaries[role]), "asio", "handshake")
            if websocket_origin is not None:
                command += (websocket_origin,)
        specs.append(ChildSpec(role, service, role, command, child, health[role], runtime is not None))
    return Settings(repo, state, logs, tuple(specs), all_ports, args.startup_timeout,
                    args.stop_timeout, args.probe_timeout, args.kill_timeout,
                    attempts, args.restart_backoff_base, args.restart_backoff_max)


def private_directory(path):
    """Refuse public or foreign-owned output directories instead of chmodding them."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or \
            stat.S_IMODE(info.st_mode) & 0o077:
        raise ConfigurationError("output directories must be private and owned")


def private_file(path):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                         os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    return os.fdopen(descriptor, "w", encoding="utf-8", buffering=1)


def check_ports(ports):
    """Reject occupied listeners before starting; children still own bind races."""
    with ExitStack() as stack:
        for port in ports:
            peer = stack.enter_context(socket.socket())
            peer.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                peer.bind(("127.0.0.1", port))
            except OSError:
                raise ConfigurationError("a configured listener is unavailable") from None


def health_length(header):
    lines = header.decode("ascii").split("\r\n")
    if not 1 <= len(lines) <= 64:
        raise ValueError("invalid health header")
    status = lines[0].split(" ", 2)
    if len(status) != 3 or status[0] not in ("HTTP/1.0", "HTTP/1.1") or status[1] != "200":
        raise ValueError("not ready")
    headers = unique_object((key.strip().lower(), value.strip())
                            for key, value in (line.split(":", 1) for line in lines[1:]))
    length = headers.get("content-length", "")
    if "transfer-encoding" in headers or not length.isascii() or not length.isdecimal():
        raise ValueError("invalid health framing")
    if len(length) > 5 or not 0 < int(length) <= MAX_HEALTH_BODY:
        raise ValueError("invalid health body size")
    return int(length)


def health_body(body, service, node_id=None):
    state = json.loads(body, object_pairs_hook=unique_object)
    return isinstance(state, dict) and state.get("service") == service and \
        (node_id is None or state.get("node_id") == node_id) and \
        state.get("alive") is True and state.get("ready") is True


HEALTH_REQUEST = (b"GET /health/ready HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                  b"Connection: close\r\n\r\n")


def health_ready(port, service, timeout, node_id=None):
    """Read one startup HTTP message under a bounded whole-request deadline."""
    deadline = time.monotonic() + timeout
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as peer:
            def receive(maximum):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError()
                peer.settimeout(remaining)
                data = peer.recv(maximum)
                if not data:
                    raise ValueError("incomplete HTTP message")
                return data
            peer.settimeout(max(.001, deadline - time.monotonic()))
            peer.sendall(HEALTH_REQUEST)
            message = b""
            while b"\r\n\r\n" not in message:
                if len(message) >= MAX_HEALTH_HEADER:
                    return False
                message += receive(min(1024, MAX_HEALTH_HEADER - len(message)))
            header, body = message.split(b"\r\n\r\n", 1)
            length = health_length(header)
            if len(body) > length:
                return False
            while len(body) < length:
                body += receive(length - len(body))
            return health_body(body, service, node_id)
    except (OSError, ValueError, UnicodeError, RecursionError):
        return False


class HealthProbe:
    """One finite nonblocking recovery probe, polled by the supervisor owner."""
    def __init__(self, spec, deadline):
        self.service, self.node_id, self.deadline = spec.service, spec.node_id, deadline
        self.socket = socket.socket()
        self.stage, self.sent, self.message = "connect", 0, b""
        self.length = None
        self.result = None
        try:
            self.socket.setblocking(False)
            error = self.socket.connect_ex(("127.0.0.1", spec.health_port))
            if error == 0:
                self.stage = "write"
            elif error not in (errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY):
                self.finish(False)
        except OSError:
            self.finish(False)

    def finish(self, result):
        self.result = result
        self.socket.close()

    def close(self):
        if self.result is None:
            self.finish(False)

    def advance(self, readable, writable, now):
        if self.result is not None:
            return
        if now >= self.deadline:
            return self.finish(False)
        try:
            if self.stage == "connect" and writable:
                if self.socket.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
                    return self.finish(False)
                self.stage = "write"
            if self.stage == "write" and writable:
                count = self.socket.send(HEALTH_REQUEST[self.sent:])
                if not count:
                    return self.finish(False)
                self.sent += count
                if self.sent == len(HEALTH_REQUEST):
                    self.stage = "read"
            if self.stage == "read" and readable:
                cap = MAX_HEALTH_HEADER if self.length is None else self.length
                remaining = cap - len(self.message)
                if remaining <= 0:
                    return self.finish(False)
                data = self.socket.recv(min(4096, remaining))
                if not data:
                    return self.finish(False)
                self.message += data
                if self.length is None and b"\r\n\r\n" in self.message:
                    header, self.message = self.message.split(b"\r\n\r\n", 1)
                    self.length = health_length(header)
                if self.length is None and len(self.message) >= MAX_HEALTH_HEADER:
                    return self.finish(False)
                if self.length is not None and len(self.message) >= self.length:
                    self.finish(len(self.message) == self.length and
                                health_body(self.message, self.service, self.node_id))
        except BlockingIOError:
            pass
        except (OSError, ValueError, UnicodeError, RecursionError):
            self.finish(False)


@dataclass
class Child:
    spec: ChildSpec
    process: subprocess.Popen
    attempt: int
    ready: bool = False
    retired: bool = False
    reload_generation: int = 0


@dataclass
class RoleState:
    spec: ChildSpec
    child: Child | None = None
    phase: str = "initial"
    attempts: int = 0
    due: float = 0
    deadline: float = 0
    next_probe: float = 0
    probe: HealthProbe | None = None

    def close_probe(self):
        if self.probe is not None:
            self.probe.close()
            self.probe = None


class RestartBudget:
    """Single-owner rolling admission history, bounded to five restart attempts."""
    def __init__(self):
        self.admissions = deque()

    def admit(self, now):
        """Consume one slot or return its next monotonic deadline; (now-60, now]."""
        while self.admissions and now >= self.admissions[0] + RESTART_WINDOW_SECONDS:
            self.admissions.popleft()
        if len(self.admissions) >= RESTART_LIMIT:
            return self.admissions[0] + RESTART_WINDOW_SECONDS
        self.admissions.append(now)
        return None


class Supervisor:
    """One owner supervises independent role budgets, probes, signals, and joins."""
    def __init__(self, settings):
        self.settings = settings
        self.children = []
        self.roles = {spec.role: RoleState(spec) for spec in settings.specs}
        self.stop_signal = None
        self.reload_pending = False
        self.reload_generation = 0
        self.running = False
        self.degraded = False
        self.forced = False
        self.events = None
        self.stdout_open = True
        self.jitter = random.SystemRandom()
        self.restart_budget = RestartBudget()
        self.run_id = str(os.getpid()) + "-" + str(time.time_ns())

    def emit(self, event, **fields):
        if fields.get("role") in self.roles:
            spec = self.roles[fields["role"]].spec
            fields.update(service=spec.service, node_id=spec.node_id)
        row = json.dumps(dict(component="supervisor", event=event,
                              monotonic_seconds=time.monotonic(), **fields),
                         separators=(",", ":"), allow_nan=False)
        if self.events is not None:
            self.events.write(row + "\n")
        if self.stdout_open:
            try:
                print(row, flush=True)
            except BrokenPipeError:
                self.stdout_open = False

    def signal(self, number, _frame):
        if number == signal.SIGHUP:
            self.reload_pending = True
        else:
            self.stop_signal = number

    def inspect(self):
        if self.stop_signal is not None:
            raise StopRequested()
        if not self.running:
            for child in self.children:
                code = child.process.poll()
                if code is not None:
                    self.emit("unexpected_exit", role=child.spec.role,
                              pid=child.process.pid, exit_code=code)
                    raise StackFailure()
        if self.reload_pending:
            self.reload_pending = False
            self.reload_generation += 1
        for role in self.roles.values():
            child = role.child
            if child is not None and child.ready and child.spec.reloadable and \
                    child.reload_generation < self.reload_generation:
                child.process.send_signal(signal.SIGHUP)
                child.reload_generation = self.reload_generation
                self.emit("reload", role=child.spec.role, pid=child.process.pid)

    def spawn(self, spec, attempt):
        name = spec.role + "-" + self.run_id + "-" + str(attempt) + ".log"
        with private_file(self.settings.logs / name) as output:
            process = subprocess.Popen(spec.command, cwd=self.settings.repo,
                                       env=spec.environment, stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=output, close_fds=True,
                                       start_new_session=True)
        child = Child(spec, process, attempt)
        self.children.append(child)
        self.roles[spec.role].child = child
        self.emit("started", role=spec.role, pid=process.pid, attempt=attempt)
        return child

    def start(self, spec):
        self.inspect()
        child = self.spawn(spec, 0)
        deadline = time.monotonic() + self.settings.startup_timeout
        while True:
            self.inspect()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.emit("readiness_timeout", role=spec.role, pid=child.process.pid)
                raise StackFailure()
            if health_ready(spec.health_port, spec.service,
                            min(remaining, self.settings.probe_timeout), spec.node_id):
                child.ready = True
                self.roles[spec.role].phase = "healthy"
                self.inspect()
                self.emit("ready", role=spec.role, pid=child.process.pid)
                return
            time.sleep(min(.05, max(0, deadline - time.monotonic())))

    def schedule_restart(self, role, now):
        role.close_probe()
        if role.child is not None:
            role.child.retired = True
            role.child = None
        if role.attempts >= self.settings.restart_attempts:
            role.phase = "degraded"
            self.degraded = True
            self.emit("degraded", role=role.spec.role, attempts=role.attempts)
            return
        cap = min(self.settings.restart_backoff_max,
                  self.settings.restart_backoff_base * 2 ** role.attempts)
        delay = self.jitter.uniform(0, cap)
        role.phase, role.due = "backoff", now + delay
        self.emit("restart_scheduled", role=role.spec.role, attempt=role.attempts + 1,
                  backoff_ms=round(delay * 1000, 3), backoff_cap_ms=round(cap * 1000, 3))

    def begin_recovery_stop(self, role, now):
        role.close_probe()
        role.child.ready = False
        role.phase, role.deadline = "terminating", now + self.settings.stop_timeout
        self.emit("restart_readiness_timeout", role=role.spec.role,
                  pid=role.child.process.pid, attempt=role.attempts)
        try:
            os.killpg(role.child.process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    def monitor(self):
        """Advance each role without waiting for another role's health or exit."""
        self.inspect()
        now = time.monotonic()
        for role in self.roles.values():
            if role.child is not None:
                code = role.child.process.poll()
                if code is not None:
                    if role.phase == "degraded":
                        role.child.retired = True
                        role.child = None
                        continue
                    self.emit("unexpected_exit" if role.phase in ("healthy", "starting")
                              else "restart_stopped", role=role.spec.role,
                              pid=role.child.process.pid, exit_code=code)
                    self.schedule_restart(role, now)
            if role.phase == "backoff" and now >= role.due:
                # All roles, including Storage, share this gate. Count before
                # spawn so failed opens/execs also consume a restart attempt.
                admitted_at = time.monotonic()
                deferred_until = self.restart_budget.admit(admitted_at)
                if deferred_until is not None:
                    role.due = deferred_until
                    self.emit("restart_budget_deferred", role=role.spec.role,
                              attempt=role.attempts + 1, window_used=RESTART_LIMIT,
                              window_limit=RESTART_LIMIT, window_seconds=RESTART_WINDOW_SECONDS,
                              retry_at_monotonic_seconds=deferred_until,
                              retry_after_ms=round((deferred_until - admitted_at) * 1000, 3))
                    continue
                role.attempts += 1
                self.emit("restart_budget_admitted", role=role.spec.role, attempt=role.attempts,
                          window_used=len(self.restart_budget.admissions),
                          window_limit=RESTART_LIMIT, window_seconds=RESTART_WINDOW_SECONDS)
                try:
                    self.spawn(role.spec, role.attempts)
                except OSError:
                    self.emit("restart_spawn_failed", role=role.spec.role, attempt=role.attempts)
                    self.schedule_restart(role, time.monotonic())
                    continue
                role.phase, role.deadline = "starting", time.monotonic() + self.settings.startup_timeout
                role.next_probe = now
            if role.phase == "starting":
                if now >= role.deadline:
                    self.begin_recovery_stop(role, now)
                elif role.probe is not None and role.probe.result is not None:
                    accepted = role.probe.result
                    role.close_probe()
                    if accepted:
                        role.child.ready = True
                        role.phase = "healthy"
                        self.emit("recovered", role=role.spec.role, pid=role.child.process.pid,
                                  attempt=role.attempts)
                    else:
                        role.next_probe = now + .05
                if role.phase == "starting" and role.probe is None and now >= role.next_probe:
                    try:
                        role.probe = HealthProbe(role.spec, min(role.deadline,
                                                              now + self.settings.probe_timeout))
                    except OSError:
                        # Resource failure consumes this role's readiness budget;
                        # it must not terminate already healthy bystanders.
                        role.next_probe = now + .05
            if role.phase in ("terminating", "killing") and now >= role.deadline:
                if role.phase == "terminating":
                    self.forced = True
                    role.phase, role.deadline = "killing", now + self.settings.kill_timeout
                    self.emit("forced_kill", role=role.spec.role, pid=role.child.process.pid,
                              scope="recovery")
                    try:
                        os.killpg(role.child.process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    # Never create another child while its predecessor remains unjoined.
                    role.phase = "degraded"
                    self.degraded = True
                    self.emit("join_timeout", role=role.spec.role, pid=role.child.process.pid)
        probes = [role.probe for role in self.roles.values()
                  if role.probe is not None and role.probe.result is None]
        readable = [probe.socket for probe in probes if probe.stage == "read"]
        writable = [probe.socket for probe in probes if probe.stage != "read"]
        ready_read, ready_write, _ = select.select(readable, writable, [], .05)
        now = time.monotonic()
        for probe in probes:
            probe.advance(probe.socket in ready_read, probe.socket in ready_write, now)

    def stop(self):
        clean = True
        for role in self.roles.values():
            role.close_probe()
        ordered = [child for spec in reversed(self.settings.specs) for child in reversed(self.children)
                   if child.spec.role == spec.role]
        for child in ordered:
            process, role = child.process, child.spec.role
            try:
                self.emit("stopping", role=role, pid=process.pid)
            except OSError:
                clean = False
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=self.settings.stop_timeout)
                except subprocess.TimeoutExpired:
                    clean = False
                    try:
                        self.emit("forced_kill", role=role, pid=process.pid, scope="shutdown")
                    except OSError:
                        pass
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    try:
                        process.wait(timeout=self.settings.kill_timeout)
                    except subprocess.TimeoutExpired:
                        try:
                            self.emit("join_timeout", role=role, pid=process.pid)
                        except OSError:
                            pass
            if process.poll() is None or not child.retired and process.returncode != 0:
                clean = False
            try:
                self.emit("stopped", role=role, pid=process.pid, exit_code=process.poll())
            except OSError:
                clean = False
        return clean

    def run(self):
        old_handlers = {}
        code = 0
        os.umask(0o077)
        with ExitStack() as resources:
            private_directory(self.settings.state)
            private_directory(self.settings.logs)
            private_directory(self.settings.state / "lobby")
            for spec in self.settings.specs:
                if spec.service == "room":
                    private_directory(self.settings.state / spec.node_id)
            lock_fd = os.open(self.settings.state / "supervisor.lock",
                              os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            lock = resources.enter_context(os.fdopen(lock_fd, "r+"))
            info = os.fstat(lock.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or \
                    stat.S_IMODE(info.st_mode) & 0o077 or info.st_nlink != 1:
                raise ConfigurationError("supervisor lock must be private and owned")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ConfigurationError("state directory already supervised") from None
            check_ports(self.settings.ports)
            self.events = resources.enter_context(private_file(
                self.settings.logs / ("supervisor-" + self.run_id + ".jsonl")))
            for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                old_handlers[number] = signal.signal(number, self.signal)
            try:
                for spec in self.settings.specs:
                    self.start(spec)
                self.running = True
                self.emit("stack_ready")
                while True:
                    self.monitor()
            except StopRequested:
                self.emit("stop_requested", signal=self.stop_signal)
            except (StackFailure, OSError, ValueError):
                code = 1
                try:
                    self.emit("failure")
                except OSError:
                    pass
            finally:
                if not self.stop() or self.degraded or self.forced:
                    code = 1
                try:
                    self.emit("finished", exit_code=code, degraded=self.degraded)
                finally:
                    for number, handler in old_handlers.items():
                        signal.signal(number, handler)
                    self.events = None
        return code

def main(argv=None):
    try:
        settings = configuration(arguments(argv), os.environ)
        return Supervisor(settings).run()
    except ConfigurationError as error:
        print(json.dumps(dict(component="supervisor", event="invalid_configuration",
                              reason=str(error)), separators=(",", ":")), flush=True)
        return 2
    except (OSError, ValueError):
        # Exception messages can contain environment credentials or operator paths.
        print('{"component":"supervisor","event":"startup_failure"}', flush=True)
        return 2


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    raise SystemExit(main())

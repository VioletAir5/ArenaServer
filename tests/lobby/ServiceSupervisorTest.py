#!/usr/bin/env python3
"""Supervisor-only executable-fixture contracts; not real service acceptance."""
import argparse
import importlib.util
import io
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
ROLES = ("storage", "auth", "room-a", "room-b", "lobby", "gateway")
PORT_NAMES = (*ROLES, "gateway-ws", *(role + "-health" for role in ROLES))
FIXTURE = r'''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import signal
import socket
import sys
import time

role = os.environ["ARENA_NODE_ID"]
service = "room" if "ARENA_ROOM_PORT" in os.environ else role
config = json.loads(Path(".supervisor-fixture.json").read_text())
behavior = config.get(role, {})
running = True

def event(name, **values):
    print(json.dumps(dict(fixture=role, event=name, **values)), flush=True)

def stop(*_):
    global running
    running = False

def reload(*_):
    event("reload")

signal.signal(signal.SIGTERM, signal.SIG_IGN if behavior.get("ignore_term") else stop)
signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGHUP, reload)
event("environment", names=sorted(os.environ))
if behavior.get("fail_start"):
    raise SystemExit(17)

if role == "storage":
    ports = [int(sys.argv[sys.argv.index("--port") + 1])]
elif role == "auth":
    ports = [int(os.environ["ARENA_AUTH_PORT"])]
elif service == "room":
    ports = [int(os.environ["ARENA_ROOM_PORT"])]
elif role == "lobby":
    ports = [int(os.environ["ARENA_LOBBY_PORT"])]
else:
    ports = [int(os.environ["ARENA_TCP_PORT"]), int(os.environ["ARENA_WS_PORT"])]
listeners = []
try:
    for port in (*ports, int(os.environ["ARENA_HEALTH_PORT"])):
        listener = socket.socket()
        listeners.append(listener)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen(8)
    health = listeners[-1]
    health.settimeout(.05)
    event("listening")
    while running:
        try:
            peer, _ = health.accept()
        except socket.timeout:
            continue
        with peer:
            peer.settimeout(.2)
            try:
                request = b""
                while b"\r\n\r\n" not in request and len(request) < 4096:
                    part = peer.recv(4096 - len(request))
                    if not part:
                        break
                    request += part
                if not request.startswith(b"GET /health/ready HTTP/1.1\r\n"):
                    continue
                ready = not behavior.get("never_ready") and not behavior.get("false_ack")
                body = json.dumps(dict(service=service, node_id="another-node" if behavior.get("wrong_node") else role, alive=True, ready=ready)).encode()
                if behavior.get("large_body"):
                    body = b"x" * 20000
                status = 200 if ready or behavior.get("false_ack") else 503
                peer.sendall((f"HTTP/1.1 {status} Test\r\nContent-Length: {len(body)}\r\n"
                              "Connection: close\r\n\r\n").encode())
                if behavior.get("slow_body"):
                    for byte in body:
                        if not running:
                            break
                        peer.sendall(bytes([byte]))
                        time.sleep(.02)
                else:
                    peer.sendall(body)
            except OSError:
                pass
finally:
    for listener in listeners:
        listener.close()
event("stopped")
'''


class ServiceSupervisorTest(unittest.TestCase):
    def setUp(self):
        self.fd_before = len(os.listdir("/proc/self/fd"))
        self.temporary = tempfile.TemporaryDirectory(prefix="arena-supervisor-")
        self.root = Path(self.temporary.name)
        self.repo, self.build = self.root / "repo", self.root / "build"
        self.repo.mkdir()
        self.build.mkdir()
        self.state, self.logs = self.root / "state", self.root / "logs"
        source = self.repo / "services/storage/server.py"
        source.parent.mkdir(parents=True)
        source.write_text(FIXTURE)
        for relative in ("services/auth/ArenaAuth", "services/lobby/ArenaLobby",
                         "services/gateway/app/ArenaServer", "services/room/worker/ArenaRoom"):
            path = self.build / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("#!" + sys.executable + "\n" + FIXTURE.split("\n", 1)[1])
            path.chmod(0o700)
        descriptor = self.build / "shared/generated/rpc.desc"
        descriptor.parent.mkdir(parents=True)
        descriptor.write_bytes(b"supervisor executable fixture; not a real protobuf descriptor")
        self.behavior = self.repo / ".supervisor-fixture.json"
        self.behavior.write_text("{}")
        self.environment = {name: value for name, value in os.environ.items()
                            if not name.startswith(("ARENA_", "PG"))}
        self.secret_values = [secrets.token_hex(32) for _ in range(8)]
        names = ("ARENA_STORAGE_AUTH_TOKEN", "ARENA_STORAGE_LOBBY_TOKEN",
                 "ARENA_AUTH_TOKEN", "ARENA_LOBBY_TOKEN", "ARENA_JWT_KEY",
                 "PGPASSWORD", "ARENA_INTERNAL_TOKEN", "ARENA_ROOM_TOKEN")
        self.environment.update(zip(names, self.secret_values))
        self.environment.update(PGHOST="/explicit/unused/fixture/socket", PGPORT="5432",
                                PGDATABASE="existing_fixture_db", PGUSER="fixture_owner",
                                PGSERVICE="must-not-inherit", ARENA_ACCOUNTS_FILE="forbidden")
        self.ports = {}
        sockets = []
        try:
            for name in PORT_NAMES:
                peer = socket.socket()
                peer.bind(("127.0.0.1", 0))
                sockets.append(peer)
                self.ports[name] = peer.getsockname()[1]
        finally:
            for peer in sockets:
                peer.close()
        self.launchers = []
        self.output = self.root / "launcher.stdout"

    def command(self, extra=()):
        command = [sys.executable, str(ROOT / "tools/runtime/RunServices.py"),
                   "--repo-root", str(self.repo), "--build-dir", str(self.build),
                   "--python", sys.executable, "--state-dir", str(self.state),
                   "--log-dir", str(self.logs), "--startup-timeout", "2",
                   "--stop-timeout", ".3", "--kill-timeout", "1",
                   "--probe-timeout", ".1"]
        for name, port in self.ports.items():
            if name in ('room-a','room-b'):
                command.extend(("--room-node", name+":"+str(port)))
            elif name in ('room-a-health','room-b-health'):
                command.extend(("--room-health-port", name.removesuffix('-health')+":"+str(port)))
            else:
                command.extend(("--" + name + "-port", str(port)))
        return [*command, *extra]

    def start(self, *, extra=(), environment=None):
        self.output = self.root / ("launcher-" + str(len(self.launchers)) + ".stdout")
        descriptor = os.open(self.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as output:
            process = subprocess.Popen(self.command(extra), env=environment or self.environment,
                                       stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                       close_fds=True, start_new_session=True)
        self.launchers.append((process, self.output))
        return process

    def rows(self, path=None):
        path = path or self.output
        result = []
        if path.exists():
            for line in path.read_text().splitlines():
                try:
                    result.append(json.loads(line))
                except ValueError:
                    pass
        return result

    def until(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.01)
        self.assertTrue(predicate(), "supervisor executable fixture deadline")

    def ready(self, process):
        self.until(lambda: process.poll() is not None or any(
            row.get("event") == "stack_ready" for row in self.rows()))
        self.assertIsNone(process.poll(), self.output.read_text())

    def stop(self, process, number=signal.SIGTERM, expected=0):
        process.send_signal(number)
        self.assertEqual(process.wait(timeout=6), expected, self.output.read_text())
        self.assert_joined()

    def assert_joined(self):
        for _, output in self.launchers:
            for row in self.rows(output):
                if row.get("event") == "started":
                    self.assertFalse(Path("/proc").joinpath(str(row["pid"])).exists(),
                                     "managed child was not joined")

    def fixture_rows(self, role):
        return [row for path in self.logs.glob(role + "-*.log") for row in self.rows(path)]

    def assert_private_and_redacted(self):
        self.assertEqual(stat.S_IMODE(self.logs.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
        for role in ("room-a", "room-b"):
            self.assertEqual(stat.S_IMODE((self.state/role).stat().st_mode), 0o700)
        paths = [*self.logs.iterdir(), *(path for _, path in self.launchers)]
        for path in paths:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            text = path.read_text()
            for secret in self.secret_values:
                self.assertNotIn(secret, text)

    def tearDown(self):
        try:
            for process, _ in self.launchers:
                if process.poll() is None:
                    process.send_signal(signal.SIGTERM)
                    try:
                        process.wait(timeout=6)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait(timeout=2)
            self.assert_joined()
        finally:
            self.temporary.cleanup()
        self.assertEqual(len(os.listdir("/proc/self/fd")), self.fd_before,
                         "test retained a launcher, log, or socket descriptor")

    def test_ordered_start_stop_and_role_environment(self):
        process = self.start()
        self.ready(process)
        rows = self.rows()
        self.assertEqual([row["role"] for row in rows if row["event"] == "ready"], list(ROLES))
        allowed = {
            "storage": {"ARENA_NODE_ID", "ARENA_HEALTH_PORT", "ARENA_STORAGE_CALLER_TOKENS"},
            "auth": {"ARENA_NODE_ID", "ARENA_HEALTH_PORT", "ARENA_AUTH_PORT",
                     "ARENA_STORAGE_PORT", "ARENA_AUTH_TOKEN", "ARENA_STORAGE_AUTH_TOKEN",
                     "ARENA_JWT_KEY"},
            "lobby": {"ARENA_NODE_ID", "ARENA_HEALTH_PORT", "ARENA_LOBBY_PORT",
                      "ARENA_AUTH_PORT", "ARENA_STORAGE_PORT", "ARENA_AUTH_TOKEN",
                      "ARENA_LOBBY_TOKEN", "ARENA_STORAGE_LOBBY_TOKEN", "ARENA_LOBBY_STATE_DIR",
                      "ARENA_ROOM_TOKEN", "ARENA_ROOM_NODES"},
            "gateway": {"ARENA_NODE_ID", "ARENA_HEALTH_PORT", "ARENA_TCP_PORT",
                        "ARENA_WS_PORT", "ARENA_LOBBY_PORT", "ARENA_LOBBY_TOKEN"},
        }
        for room in ('room-a','room-b'):
            allowed[room] = {'ARENA_NODE_ID','ARENA_HEALTH_PORT','ARENA_ROOM_PORT',
                             'ARENA_ROOM_TOKEN','ARENA_ROOM_STATE_DIR'}
        for role in ROLES:
            environment = next(row for row in self.fixture_rows(role)
                               if row["event"] == "environment")["names"]
            self.assertEqual({name for name in environment if name.startswith("ARENA_")},
                             allowed[role])
            pg = {name for name in environment if name.startswith("PG")}
            self.assertEqual(pg, {"PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD"}
                             if role == "storage" else set())
        self.stop(process)
        self.assertEqual([row["role"] for row in self.rows() if row["event"] == "stopping"],
                         list(reversed(ROLES)))
        self.assertFalse(any(row["event"] == "forced_kill" for row in self.rows()))
        self.assert_private_and_redacted()

    def test_startup_failure_joins_preceding_children(self):
        self.behavior.write_text(json.dumps({"lobby": {"fail_start": True}}))
        process = self.start()
        self.assertEqual(process.wait(timeout=6), 1)
        self.assertEqual([row["role"] for row in self.rows() if row["event"] == "started"],
                         ["storage", "auth", "room-a", "room-b", "lobby"])
        self.assertEqual([row["role"] for row in self.rows() if row["event"] == "stopping"],
                         ["lobby", "room-b", "room-a", "auth", "storage"])
        self.assert_joined()
        self.assert_private_and_redacted()

    def test_health_timeout_malformed_false_ack_and_slow_read_are_bounded(self):
        for behavior in ("never_ready", "false_ack", "large_body", "slow_body"):
            with self.subTest(behavior=behavior):
                self.behavior.write_text(json.dumps({"auth": {behavior: True}}))
                start = time.monotonic()
                process = self.start(extra=("--startup-timeout", ".35"))
                self.assertEqual(process.wait(timeout=5), 1)
                self.assertLess(time.monotonic() - start, 3)
                self.assertFalse(any(row.get("role") == "lobby" for row in self.rows()))
                self.assertTrue(any(row["event"] == "readiness_timeout" for row in self.rows()))
                self.assert_joined()

    def initial_pids(self):
        return {row["role"]: row["pid"] for row in self.rows()
                if row["event"] == "started" and row["attempt"] == 0}

    def current_pid(self, role):
        return [row["pid"] for row in self.rows()
                if row["event"] == "started" and row["role"] == role][-1]

    def assert_bystanders_alive(self, pids, excluded):
        for role, pid in pids.items():
            if role not in excluded:
                self.assertTrue(Path("/proc", str(pid)).exists(), role + " was cascaded")
                self.assertEqual(self.current_pid(role), pid)

    def test_runtime_auth_exit_recovers_without_restarting_other_roles(self):
        process = self.start()
        self.ready(process)
        pids = self.initial_pids()
        descriptor_count = len(os.listdir(f"/proc/{process.pid}/fd"))
        os.kill(pids["auth"], signal.SIGKILL)
        self.until(lambda: any(row["event"] == "recovered" and row["role"] == "auth"
                               for row in self.rows()))
        self.assertIsNone(process.poll())
        self.assertNotEqual(self.current_pid("auth"), pids["auth"])
        self.assert_bystanders_alive(pids, {"auth"})
        self.until(lambda: len(os.listdir(f"/proc/{process.pid}/fd")) == descriptor_count)
        schedules = [row for row in self.rows() if row["event"] == "restart_scheduled"]
        self.assertEqual(len(schedules), 1)
        self.assertLessEqual(schedules[0]["backoff_ms"], schedules[0]["backoff_cap_ms"])
        self.stop(process)
        self.assertEqual(sum(row["event"] == "started" for row in self.rows()), len(ROLES)+1)
        self.assertEqual(len(list(self.logs.glob("auth-*.log"))), 2)
        self.assert_private_and_redacted()

    def test_lifetime_budget_does_not_reset_after_healthy_restarts(self):
        process = self.start(extra=("--restart-attempts", "2", "--restart-backoff-base", ".01",
                                    "--restart-backoff-max", ".05"))
        self.ready(process)
        pids = self.initial_pids()
        for attempt in (1, 2):
            os.kill(self.current_pid("auth"), signal.SIGKILL)
            self.until(lambda: any(row["event"] == "recovered" and row["role"] == "auth"
                                   and row["attempt"] == attempt for row in self.rows()))
            self.assert_bystanders_alive(pids, {"auth"})
        os.kill(self.current_pid("auth"), signal.SIGKILL)
        self.until(lambda: any(row["event"] == "degraded" and row["role"] == "auth"
                               for row in self.rows()))
        self.assertIsNone(process.poll())
        self.assert_bystanders_alive(pids, {"auth"})
        time.sleep(.15)
        auth = [row for row in self.rows() if row["event"] == "started" and row["role"] == "auth"]
        self.assertEqual([row["attempt"] for row in auth], [0, 1, 2])
        self.assertFalse(any(row["event"] == "stopping" for row in self.rows()))
        self.stop(process, expected=1)

    def test_zero_budget_degrades_only_failed_role_until_operator_stop(self):
        process = self.start(extra=("--restart-attempts", "0"))
        self.ready(process)
        pids = self.initial_pids()
        os.kill(pids["auth"], signal.SIGKILL)
        self.until(lambda: any(row["event"] == "degraded" for row in self.rows()))
        self.assertIsNone(process.poll())
        self.assert_bystanders_alive(pids, {"auth"})
        self.assertEqual(sum(row["event"] == "started" for row in self.rows()), len(ROLES))
        self.stop(process, expected=1)

    def test_slow_recovery_probe_does_not_block_another_roles_recovery(self):
        process = self.start(extra=("--restart-attempts", "1", "--startup-timeout", "1.2",
                                    "--probe-timeout", "1", "--restart-backoff-base", ".01",
                                    "--restart-backoff-max", ".05"))
        self.ready(process)
        pids = self.initial_pids()
        self.behavior.write_text(json.dumps({"auth": {"slow_body": True}}))
        os.kill(pids["auth"], signal.SIGKILL)
        self.until(lambda: sum(row["event"] == "started" and row["role"] == "auth"
                               for row in self.rows()) == 2)
        os.kill(pids["gateway"], signal.SIGKILL)
        self.until(lambda: any(row["event"] == "recovered" and row["role"] == "gateway"
                               for row in self.rows()))
        self.assert_bystanders_alive(pids, {"auth", "gateway"})
        self.until(lambda: any(row["event"] == "degraded" and row["role"] == "auth"
                               for row in self.rows()))
        rows = self.rows()
        recovered = next(index for index, row in enumerate(rows)
                         if row["event"] == "recovered" and row["role"] == "gateway")
        expired = next(index for index, row in enumerate(rows)
                       if row["event"] == "restart_readiness_timeout" and row["role"] == "auth")
        self.assertLess(recovered, expired, "slow Auth health blocked Gateway recovery")
        self.assertIsNone(process.poll())
        self.assertEqual(sum(row["event"] == "started" and row["role"] == "auth"
                             for row in self.rows()), 2)
        self.stop(process, expected=1)

    def test_sigint_forced_kill_is_explicit_and_nonzero(self):
        self.behavior.write_text(json.dumps({"auth": {"ignore_term": True}}))
        process = self.start()
        self.ready(process)
        self.stop(process, signal.SIGINT, expected=1)
        self.assertEqual([row["role"] for row in self.rows() if row["event"] == "forced_kill"],
                         ["auth"])

    def test_hup_only_reloads_configured_existing_children(self):
        configurations = []
        for role in ("lobby", "gateway"):
            path = self.root / (role + ".json")
            path.write_text("{}")
            configurations.extend(("--" + role + "-runtime-config", str(path)))
        process = self.start(extra=configurations)
        self.ready(process)
        before = [(row["role"], row["pid"]) for row in self.rows() if row["event"] == "started"]
        process.send_signal(signal.SIGHUP)
        self.until(lambda: all(any(row["event"] == "reload" for row in self.fixture_rows(role))
                               for role in ("lobby", "gateway")))
        self.assertFalse(any(row["event"] == "reload" for role in ("storage", "auth", "room-a", "room-b")
                             for row in self.fixture_rows(role)))
        self.assertEqual(before, [(row["role"], row["pid"]) for row in self.rows()
                                  if row["event"] == "started"])
        self.stop(process)
        self.assert_private_and_redacted()

    def test_invalid_inputs_fail_before_any_child_and_do_not_echo_secret(self):
        cases = [(("--gateway-backend", "epoll"), None),
                 (("--auth-port", str(self.ports["storage"])), None),
                 (("--probe-timeout", "nan"), None),
                 (("--stop-timeout", "0"), None),
                 (("--restart-attempts", "1001"), None),
                 (("--restart-backoff-max", "nan"), None)]
        for missing in ("ARENA_JWT_KEY", "ARENA_LOBBY_TOKEN", "ARENA_ROOM_TOKEN", "PGHOST", "PGUSER"):
            environment = dict(self.environment)
            environment.pop(missing)
            cases.append(((), environment))
        for extra, environment in cases:
            with self.subTest(extra=extra, missing=environment is not None):
                process = self.start(extra=extra, environment=environment)
                self.assertEqual(process.wait(timeout=4), 2)
                self.assertFalse(any(row["event"] == "started" for row in self.rows()))
                for secret in self.secret_values:
                    self.assertNotIn(secret, self.output.read_text())

    def test_explicit_virtualenv_interpreter_and_credential_values_are_preserved(self):
        path = ROOT / "tools/runtime/RunServices.py"
        spec = importlib.util.spec_from_file_location("arena_supervisor_contract", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
            interpreter = self.root / "venv/bin/python"
            interpreter.parent.mkdir(parents=True)
            interpreter.symlink_to(sys.executable)
            argv = self.command(("--python", str(interpreter)))[2:]
            settings = module.configuration(module.arguments(argv), self.environment)
            defaults, health = module.room_nodes(argparse.Namespace(room_node=[], room_health_port=[]))
            self.assertEqual(defaults, {"room-a": 7103, "room-b": 7104})
            self.assertEqual(health, {"room-a": 17103, "room-b": 17104})
            children = {child.role: child for child in settings.specs}
            self.assertEqual(children["storage"].command[0], str(interpreter))
            self.assertEqual(json.loads(children["storage"].environment[
                "ARENA_STORAGE_CALLER_TOKENS"]), {
                    "auth": self.environment["ARENA_STORAGE_AUTH_TOKEN"],
                    "lobby": self.environment["ARENA_STORAGE_LOBBY_TOKEN"]})
            self.assertEqual(children["gateway"].environment["ARENA_LOBBY_TOKEN"],
                             self.environment["ARENA_LOBBY_TOKEN"])
            self.assertEqual(children["auth"].environment["ARENA_JWT_KEY"],
                             self.environment["ARENA_JWT_KEY"])
            self.assertEqual(children["lobby"].environment["ARENA_AUTH_TOKEN"],
                             self.environment["ARENA_AUTH_TOKEN"])
            self.assertEqual(children["room-a"].service, "room")
            self.assertEqual(children["room-b"].service, "room")
            self.assertEqual(children["room-a"].node_id, "room-a")
            self.assertEqual(children["room-a"].environment["ARENA_ROOM_TOKEN"],
                             self.environment["ARENA_ROOM_TOKEN"])
            self.assertEqual(json.loads(children["lobby"].environment["ARENA_ROOM_NODES"]),
                             [dict(nodeId=node, host="127.0.0.1", port=self.ports[node])
                              for node in ("room-a", "room-b")])
            signer = children["auth"].environment["ARENA_JWT_KEY"]
            self.environment["ARENA_JWT_KEY"] = secrets.token_hex(32)
            self.assertEqual(children["auth"].environment["ARENA_JWT_KEY"], signer)
        finally:
            sys.modules.pop(spec.name, None)
    def test_room_health_cannot_acknowledge_another_node_identity(self):
        self.behavior.write_text(json.dumps({"room-a": {"wrong_node": True}}))
        process = self.start(extra=("--startup-timeout", ".35"))
        self.assertEqual(process.wait(timeout=5), 1)
        self.assertFalse(any(row.get("role") == "lobby" for row in self.rows()))
        self.assertTrue(any(row["event"] == "readiness_timeout" and row.get("role") == "room-a"
                            and row.get("service") == "room" for row in self.rows()))
        self.assert_joined()

    def test_shared_room_runtime_file_reloads_each_physical_node_without_restart(self):
        path = self.root / "rooms.json"
        path.write_text("{}")
        process = self.start(extra=("--room-runtime-config", str(path)))
        self.ready(process)
        before = self.initial_pids()
        process.send_signal(signal.SIGHUP)
        self.until(lambda: all(any(row["event"] == "reload" for row in self.fixture_rows(role))
                               for role in ("room-a", "room-b")))
        self.assertFalse(any(row["event"] == "reload" for role in ("storage", "auth", "lobby", "gateway")
                             for row in self.fixture_rows(role)))
        self.assert_bystanders_alive(before, set())
        self.stop(process)

    def test_room_failure_has_its_own_lifetime_budget_and_bystanders(self):
        process = self.start(extra=("--restart-attempts", "1"))
        self.ready(process)
        pids = self.initial_pids()
        os.kill(pids["room-a"], signal.SIGKILL)
        self.until(lambda: any(row["event"] == "recovered" and row["role"] == "room-a"
                               and row.get("service") == "room" for row in self.rows()))
        self.assert_bystanders_alive(pids, {"room-a"})
        os.kill(self.current_pid("room-a"), signal.SIGKILL)
        self.until(lambda: any(row["event"] == "degraded" and row["role"] == "room-a"
                               for row in self.rows()))
        self.assert_bystanders_alive(pids, {"room-a"})
        self.stop(process, expected=1)

    def test_room_nodes_validate_capacity_identity_ports_and_credentials(self):
        cases = [("--room-node", "room-a:7103"),  # duplicate existing physical identity
                 ("--room-node", "../bad:7103"),
                 ("--room-node", "gateway:7103"),
                 ("--room-node", "gateway-ws:7103"),
                 ("--room-health-port", "unknown:17103"),
                 ("--room-node", "room-c:"+str(self.ports["storage"]))]
        cases.append(tuple(part for index in range(15) for part in
                           ("--room-node", "room-extra-"+str(index)+":"+str(20000+index))))
        for extra in cases:
            with self.subTest(extra=extra):
                process = self.start(extra=extra)
                self.assertEqual(process.wait(timeout=4), 2)
                self.assertFalse(any(row["event"] == "started" for row in self.rows()))
        environment = dict(self.environment, ARENA_ROOM_TOKEN=self.environment["ARENA_LOBBY_TOKEN"])
        process = self.start(environment=environment)
        self.assertEqual(process.wait(timeout=4), 2)
        self.assertFalse(any(row["event"] == "started" for row in self.rows()))

    def test_global_budget_deferral_does_not_delay_operator_stop(self):
        process = self.start(extra=("--restart-attempts", "1000",
                                    "--restart-backoff-base", ".01",
                                    "--restart-backoff-max", ".05"))
        self.ready(process)
        for pid in self.initial_pids().values():
            os.kill(pid, signal.SIGKILL)
        self.until(lambda: any(row["event"] == "restart_budget_deferred" for row in self.rows()))
        self.until(lambda: sum(row["event"] == "recovered" for row in self.rows()) == 5)
        rows = self.rows()
        admitted = [row for row in rows if row["event"] == "restart_budget_admitted"]
        self.assertEqual(len(admitted), 5)
        deferred = [row for row in rows if row["event"] == "restart_budget_deferred"]
        self.assertEqual(len(deferred), 1)
        self.assertGreater(deferred[0]["retry_after_ms"], 50000)
        self.assertEqual(deferred[0]["window_used"], 5)
        times = [row["monotonic_seconds"] for row in rows]
        self.assertEqual(times, sorted(times))
        started = time.monotonic()
        self.stop(process)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(sum(row["event"] == "restart_budget_admitted" for row in self.rows()), 5)
        self.assert_joined()
        self.assert_private_and_redacted()

    def operations_module(self):
        name = "arena_supervisor_operations_contract"
        spec = importlib.util.spec_from_file_location(name, ROOT / "tools/runtime/RunServices.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        self.addCleanup(sys.modules.pop, name, None)
        spec.loader.exec_module(module)
        return module

    def capacity_profiles(self, nodes=("room-a", "room-b"), inflight=256):
        return [dict(nodeId=node, maxInflight=inflight, computeThreads=16,
                     maxPendingBytes=16 * 1024 * 1024, maxPendingOperations=65536,
                     maxRoomJobs=4, maxRoomPendingBytes=256 * 1024,
                     maxRoomPendingOperations=1028, messageBudget=257) for node in nodes]

    def test_capacity_environment_forwarding_is_exact_and_role_scoped(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        rows = self.capacity_profiles()
        rows[0]["computeThreads"] = 16.0  # Integral JSON doubles are accepted by C++.
        profiles = json.dumps(rows, indent=1)
        numeric = {
            "ARENA_MAX_PENDING_REQUESTS": "1024",
            "ARENA_GATEWAY_ROOM_INPUT_LOG_AGGREGATE": "1",
            "ARENA_AUTH_JWT_LIFETIME_SECONDS": "480",
            "ARENA_LOBBY_MAX_PEERS": "4096",
            "ARENA_PACKET_RATE_CAPACITY": "1000000",
            "ARENA_PACKET_RATE_PER_SECOND": "1000000",
            "ARENA_LOBBY_ROOM_COMMANDS": "1024",
            "ARENA_LOBBY_COORDINATOR_DATA_BYTES": "1073741824",
            "ARENA_ROOM_MAX_INFLIGHT": "256",
            "ARENA_ROOM_COMPUTE_THREADS": "0016",
            "ARENA_ROOM_MAX_ROOM_JOBS": "4",
            "ARENA_ROOM_MAX_PENDING_BYTES": "16777216",
            "ARENA_ROOM_MAX_ROOM_PENDING_BYTES": "262144",
            "ARENA_ROOM_MAX_PENDING_OPERATIONS": "65536",
            "ARENA_ROOM_MAX_ROOM_PENDING_OPERATIONS": "1028",
            "ARENA_ROOM_MESSAGE_BUDGET": "257",
        }
        with patch.object(module.subprocess, "Popen") as spawn:
            original = module.configuration(args, self.environment)
            configured = module.configuration(args, dict(self.environment, **numeric,
                ARENA_ROOM_WORKER_PROFILES=profiles))
            spawn.assert_not_called()
        before = {child.role: child for child in original.specs}
        owners = {"gateway": ("ARENA_MAX_PENDING_REQUESTS", "ARENA_PACKET_RATE_CAPACITY",
                              "ARENA_PACKET_RATE_PER_SECOND",
                              "ARENA_GATEWAY_ROOM_INPUT_LOG_AGGREGATE"),
                  "auth": ("ARENA_AUTH_JWT_LIFETIME_SECONDS",),
                  "lobby": ("ARENA_LOBBY_MAX_PEERS", "ARENA_LOBBY_ROOM_COMMANDS", "ARENA_LOBBY_COORDINATOR_DATA_BYTES"),
                  "room": ("ARENA_ROOM_MAX_INFLIGHT", "ARENA_ROOM_COMPUTE_THREADS",
                           "ARENA_ROOM_MAX_ROOM_JOBS", "ARENA_ROOM_MAX_PENDING_BYTES",
                           "ARENA_ROOM_MAX_ROOM_PENDING_BYTES", "ARENA_ROOM_MAX_PENDING_OPERATIONS",
                           "ARENA_ROOM_MAX_ROOM_PENDING_OPERATIONS", "ARENA_ROOM_MESSAGE_BUDGET")}
        for child in configured.specs:
            expected = dict(before[child.role].environment)
            expected.update({name: numeric[name] for name in owners.get(child.service, ())})
            if child.role == "lobby":
                expected["ARENA_ROOM_WORKER_PROFILES"] = profiles
            self.assertEqual(child.environment, expected)
            self.assertEqual(child.command, before[child.role].command)
            self.assertNotIn(profiles, repr(child))
        self.assertNotIn(profiles, repr(configured))
        self.assertEqual(configured.ports, original.ports)
        self.assertFalse(self.launchers)

    def test_room_input_mux_configuration_is_private_and_partitions_capacity(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        with patch.object(module.subprocess, "Popen") as spawn:
            baseline = module.configuration(args, self.environment)
            port = next(port for port in range(30000, 31000) if port not in baseline.ports)
            enabled = {module.INPUT_MUX_PORT: str(port), module.INPUT_MUX_WINDOW: "0016"}
            plan = module.configuration(args, dict(self.environment, **enabled))
            self.assertEqual(plan.ports, (*baseline.ports, port))
            before = {child.role: child for child in baseline.specs}
            for child in plan.specs:
                self.assertEqual(child.command, before[child.role].command)
                expected = dict(before[child.role].environment)
                if child.role in ("lobby", "gateway"):
                    expected.update(enabled, **{module.INPUT_MUX_WINDOW: "16"})
                self.assertEqual(child.environment, expected)
            large_mux = {
                module.INPUT_MUX_PORT: str(port),
                module.INPUT_MUX_WINDOW: "0768",
                module.INPUT_MUX_RESULT_WINDOW: "064",
                "ARENA_GATEWAY_LOBBY_MAX_INFLIGHT": "1000",
                "ARENA_LOBBY_MAX_INFLIGHT": "1024",
            }
            large = module.configuration(args, dict(self.environment, **large_mux))
            self.assertEqual(
                {child.role: (child.environment[module.INPUT_MUX_WINDOW],
                              child.environment[module.INPUT_MUX_RESULT_WINDOW])
                 for child in large.specs if module.INPUT_MUX_PORT in child.environment},
                {"gateway": ("768", "64"), "lobby": ("768", "64")})
            for overrides in (
                {module.INPUT_MUX_WINDOW: "16"},
                dict(enabled, **{module.INPUT_MUX_PORT: str(baseline.ports[0])}),
                dict(enabled, ARENA_LOBBY_MAX_PEERS="1"),
                dict(enabled, ARENA_GATEWAY_LOBBY_MAX_INFLIGHT="16"),
                dict(enabled, ARENA_GATEWAY_LOBBY_MAX_INFLIGHT="17",
                     ARENA_LOBBY_RPC_IDLE_CONNECTIONS="2")
            ):
                with self.subTest(settings=sorted(overrides)):
                    with self.assertRaises(module.ConfigurationError):
                        module.configuration(args, dict(self.environment, **overrides))
            spawn.assert_not_called()

    def test_metrics_opt_in_reaches_all_services(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        base = module.configuration(args, self.environment)
        enabled = module.configuration(args, dict(self.environment, ARENA_METRICS="1"))
        disabled = module.configuration(args, dict(self.environment, ARENA_METRICS="0"))
        for original, active, inactive in zip(base.specs, enabled.specs, disabled.specs, strict=True):
            self.assertEqual(active.environment, dict(original.environment, ARENA_METRICS="1"))
            self.assertEqual(inactive.environment, original.environment)
        for invalid in ("", "01", "true", "2"):
            with self.assertRaises(module.ConfigurationError):
                module.configuration(args, dict(self.environment, ARENA_METRICS=invalid))

    def test_trace_context_opt_in_reaches_gateway(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        base = module.configuration(args, self.environment)
        enabled = module.configuration(args, dict(self.environment, ARENA_TRACE_CONTEXT="1"))
        disabled = module.configuration(args, dict(self.environment, ARENA_TRACE_CONTEXT="0"))
        for original, active, inactive in zip(base.specs, enabled.specs, disabled.specs, strict=True):
            expected = dict(original.environment)
            if expected["ARENA_NODE_ID"] == "gateway":
                expected["ARENA_TRACE_CONTEXT"] = "1"
            self.assertEqual(active.environment, expected)
            self.assertEqual(inactive.environment, original.environment)
        with self.assertRaises(module.ConfigurationError):
            module.configuration(args, dict(self.environment, ARENA_TRACE_CONTEXT="true"))

    def test_span_socket_is_optional_and_reaches_all_roles(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        base = module.configuration(args, self.environment)
        socket_path = str(self.root / "spans.sock")
        enabled = module.configuration(args, dict(self.environment, ARENA_TRACE_SPAN_SOCKET=socket_path))
        for original, child in zip(base.specs, enabled.specs, strict=True):
            self.assertEqual(child.environment, dict(original.environment, ARENA_TRACE_SPAN_SOCKET=socket_path))
        for overrides in ({"ARENA_TRACE_SPAN_SOCKET": "relative"},
                          {"ARENA_TRACE_SPAN_SOCKET": "/" + "x" * 108},
                          {"ARENA_TRACE_SPAN_SOCKET": socket_path, "ARENA_STRUCTURED_LOG_SOCKET": socket_path}):
            with self.subTest(overrides=overrides), self.assertRaises(module.ConfigurationError):
                module.configuration(args, dict(self.environment, **overrides))

    def test_structured_log_configuration_is_optional_and_role_scoped(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        base = module.configuration(args, self.environment)
        socket_path = str(self.root / "logger.sock")
        key = "0123456789abcdef" * 4
        configured = module.configuration(args, dict(self.environment,
            ARENA_STRUCTURED_LOG_SOCKET=socket_path, ARENA_STRUCTURED_LOG_PLAYER_KEY=key))
        for original, child in zip(base.specs, configured.specs, strict=True):
            expected = dict(original.environment, ARENA_STRUCTURED_LOG_SOCKET=socket_path)
            if child.role in ("auth", "lobby"):
                expected["ARENA_STRUCTURED_LOG_PLAYER_KEY"] = key
            self.assertEqual(child.environment, expected)
            self.assertNotIn(key, repr(child))
        self.assertNotIn(key, repr(configured))

    def test_public_flow_limits_are_optional_and_have_literal_role_owners(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        values = {"ARENA_GATEWAY_LOOPBACK_ONLY": "0",
                  "ARENA_MAX_PENDING_REQUESTS": "1024", "ARENA_LOBBY_MAX_PEERS": "4096"}
        with patch.object(module.subprocess, "Popen") as spawn:
            original = module.configuration(args, self.environment)
            configured = module.configuration(args, dict(self.environment, **values))
            spawn.assert_not_called()
        before = {child.role: child for child in original.specs}
        for child in configured.specs:
            expected = dict(before[child.role].environment)
            for name in values:
                self.assertNotIn(name, before[child.role].environment)
            if child.role == "gateway":
                expected.update(ARENA_GATEWAY_LOOPBACK_ONLY="0", ARENA_MAX_PENDING_REQUESTS="1024")
            if child.role == "lobby":
                expected["ARENA_LOBBY_MAX_PEERS"] = "4096"
            self.assertEqual(child.environment, expected)
            self.assertEqual(child.command, before[child.role].command)
        self.assertEqual(configured.ports, original.ports)
        self.assertFalse(self.launchers)

    def test_websocket_origin_configures_only_the_gateway_command(self):
        module = self.operations_module()
        args = self.command()[2:]
        original = module.configuration(module.arguments(args), self.environment)
        origin = "https://arena.local:8443"
        configured = module.configuration(
            module.arguments([*args, "--gateway-ws-origin", origin]), self.environment)
        for before, after in zip(original.specs, configured.specs, strict=True):
            command = (*before.command, origin) if before.role == "gateway" else before.command
            self.assertEqual(after.command, command)
            self.assertEqual(after.environment, before.environment)
        with self.assertRaisesRegex(module.ConfigurationError, "invalid gateway WebSocket Origin"):
            module.configuration(
                module.arguments([*args, "--gateway-ws-origin", origin + "/ws"]), self.environment)

    def test_rpc_startup_environment_has_literal_role_owners_and_no_defaults(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        values = {
            "ARENA_GATEWAY_LOBBY_MAX_INFLIGHT": ("32", "gateway"),
            "ARENA_LOBBY_RPC_IDLE_CONNECTIONS": ("32", "gateway"),
            "ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS": ("4", "gateway"),
            "ARENA_LOBBY_PROBE_IDLE_CONNECTIONS": ("1", "gateway"),
            "ARENA_LOBBY_RPC_IDLE_TIMEOUT_MS": ("100", "gateway"),
            "ARENA_LOBBY_HEARTBEAT_MAX_INFLIGHT": ("4", "gateway"),
            "ARENA_LOBBY_HEARTBEAT_INTERVAL_MS": ("100", "gateway"),
            "ARENA_LOBBY_HEARTBEAT_TIMEOUT_MS": ("200", "gateway"),
            "ARENA_LOBBY_RPC_CONNECTION_REUSE": ("1", "lobby"),
            "ARENA_ROOM_RPC_IDLE_CONNECTIONS": ("256", "lobby"),
            "ARENA_ROOM_RPC_IDLE_TIMEOUT_MS": ("100", "lobby"),
            "ARENA_ROOM_RPC_CONNECTION_REUSE": ("1", "room"),
        }
        with patch.object(module.subprocess, "Popen") as spawn:
            original = module.configuration(args, self.environment)
            configured = module.configuration(args, dict(self.environment,
                **{name: value for name, (value, _) in values.items()}))
            spawn.assert_not_called()
        before = {child.role: child for child in original.specs}
        for child in configured.specs:
            expected = dict(before[child.role].environment)
            for name, (value, owner) in values.items():
                self.assertNotIn(name, before[child.role].environment)
                if child.service == owner:
                    expected[name] = value
            self.assertEqual(child.environment, expected)
            self.assertEqual(child.command, before[child.role].command)
        self.assertEqual(configured.ports, original.ports)
        self.assertFalse(self.launchers)

    def test_rpc_startup_ranges_and_relative_bounds_reject_before_spawn(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        bounds = {
            "ARENA_GATEWAY_LOBBY_MAX_INFLIGHT": (1, 1024),
            "ARENA_LOBBY_RPC_IDLE_CONNECTIONS": (0, 1024),
            "ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS": (0, 64),
            "ARENA_LOBBY_PROBE_IDLE_CONNECTIONS": (0, 1),
            "ARENA_LOBBY_RPC_IDLE_TIMEOUT_MS": (1, 1000),
            "ARENA_LOBBY_HEARTBEAT_MAX_INFLIGHT": (1, 64),
            "ARENA_LOBBY_HEARTBEAT_INTERVAL_MS": (1, 1000),
            "ARENA_LOBBY_HEARTBEAT_TIMEOUT_MS": (1, 1000),
            "ARENA_LOBBY_RPC_CONNECTION_REUSE": (0, 1),
            "ARENA_ROOM_RPC_IDLE_CONNECTIONS": (0, 4096),
            "ARENA_ROOM_RPC_IDLE_TIMEOUT_MS": (1, 1000),
            "ARENA_ROOM_RPC_CONNECTION_REUSE": (0, 1),
        }
        for name, (minimum, maximum) in bounds.items():
            invalid = (None, True, "", "-1", "+1", " 1", "1 ", "1.5", "١", str(maximum + 1), self.secret_values[0])
            if minimum:
                invalid += ("0",)
            for value in invalid:
                with self.subTest(name=name, kind=type(value).__name__), patch.object(module.subprocess, "Popen") as spawn:
                    with self.assertRaises(module.ConfigurationError) as caught:
                        module.configuration(args, dict(self.environment, **{name: value}))
                    self.assertEqual(str(caught.exception), "invalid " + name)
                    self.assertNotIn(self.secret_values[0], str(caught.exception))
                    spawn.assert_not_called()
            if minimum == 0:
                with patch.object(module.subprocess, "Popen") as spawn:
                    configured = module.configuration(args, dict(self.environment, **{name: "0"}))
                    self.assertTrue(any(child.environment.get(name) == "0" for child in configured.specs))
                    spawn.assert_not_called()
        for invalid, name in (
                ({"ARENA_GATEWAY_LOBBY_MAX_INFLIGHT": "16", "ARENA_LOBBY_MAX_INFLIGHT": "128", "ARENA_LOBBY_RPC_IDLE_CONNECTIONS": "17"}, "ARENA_LOBBY_RPC_IDLE_CONNECTIONS"),
                ({"ARENA_LOBBY_HEARTBEAT_MAX_INFLIGHT": "2", "ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS": "3"}, "ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS"),
                ({"ARENA_ROOM_RPC_IDLE_CONNECTIONS": "257"}, "ARENA_ROOM_RPC_IDLE_CONNECTIONS"),
                ({"ARENA_ROOM_RPC_IDLE_CONNECTIONS": "3", "ARENA_ROOM_WORKER_PROFILES": json.dumps(self.capacity_profiles(inflight=1))}, "ARENA_ROOM_RPC_IDLE_CONNECTIONS")):
            with patch.object(module.subprocess, "Popen") as spawn:
                with self.assertRaises(module.ConfigurationError) as caught:
                    module.configuration(args, dict(self.environment, **invalid))
                self.assertEqual(str(caught.exception), "invalid " + name)
                spawn.assert_not_called()
        self.assertFalse(self.launchers)

    def test_capacity_numeric_bounds_fail_before_spawn_and_do_not_echo_values(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        bounds = {"ARENA_MAX_PENDING_REQUESTS": (1, 1024),
                  "ARENA_LOBBY_MAX_PEERS": (1, 4096),
                  "ARENA_PACKET_RATE_CAPACITY": (1, 1000000),
                  "ARENA_PACKET_RATE_PER_SECOND": (1, 1000000),
                  "ARENA_LOBBY_ROOM_COMMANDS": (1, 65536),
                  "ARENA_LOBBY_COORDINATOR_DATA_BYTES": (1, 1073741824),
                  "ARENA_ROOM_MAX_INFLIGHT": (1, 256),
                  "ARENA_ROOM_COMPUTE_THREADS": (2, 32),
                  "ARENA_ROOM_MAX_ROOM_JOBS": (1, 256),
                  "ARENA_ROOM_MAX_PENDING_BYTES": (1, 16777216),
                  "ARENA_ROOM_MAX_ROOM_PENDING_BYTES": (1, 16777216),
                  "ARENA_ROOM_MAX_PENDING_OPERATIONS": (1, 65536),
                  "ARENA_ROOM_MAX_ROOM_PENDING_OPERATIONS": (1, 65536),
                  "ARENA_ROOM_MESSAGE_BUDGET": (1, 257)}
        for name, (minimum, maximum) in bounds.items():
            for value in (str(minimum), str(maximum)):
                with self.subTest(name=name, accepted=value), patch.object(module.subprocess, "Popen") as spawn:
                    configured = module.configuration(args, dict(self.environment, **{name: value}))
                    owners = [child for child in configured.specs if name in module.NUMERIC_ENV[child.service]]
                    self.assertTrue(owners)
                    self.assertTrue(all(child.environment[name] == value for child in owners))
                    spawn.assert_not_called()
            for value in (None, True, "", "0", str(maximum + 1), "+1", "1.5", " 1", self.secret_values[0]):
                with self.subTest(name=name, invalid_type=type(value).__name__), \
                        patch.object(module.subprocess, "Popen") as spawn:
                    with self.assertRaises(module.ConfigurationError) as caught:
                        module.configuration(args, dict(self.environment, **{name: value}))
                    self.assertEqual(str(caught.exception), "invalid " + name)
                    self.assertNotIn(self.secret_values[0], str(caught.exception))
                    spawn.assert_not_called()
        with patch.object(module.subprocess, "Popen") as spawn:
            with self.assertRaises(module.ConfigurationError):
                module.configuration(args, dict(self.environment, ARENA_ROOM_COMPUTE_THREADS="1"))
            spawn.assert_not_called()
        self.assertFalse(self.launchers)

    def test_capacity_profile_validation_rejects_bad_shapes_duplicates_and_node_sets(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        rows = self.capacity_profiles()
        texts = [None, "", "[", "{}", "[]", "[[]]", "[null]", "[true]",
                 "\ud800", " " * 65536 + json.dumps(rows),
                 json.dumps([rows[0], rows[0]]), json.dumps([rows[0]]),
                 json.dumps([dict(rows[0], nodeId="room-unknown"), rows[1]]),
                 json.dumps([dict(rows[0], nodeId="1room"), rows[1]]),
                 json.dumps([dict(rows[0], nodeId="room."), rows[1]]),
                 json.dumps([dict(rows[0], nodeId="a" * 65), rows[1]]),
                 json.dumps([dict(rows[0], nodeId=self.secret_values[0]), rows[1]]),
                 json.dumps([dict(rows[0], extra=self.secret_values[0]), rows[1]])]
        missing = dict(rows[0])
        missing.pop("messageBudget")
        texts.append(json.dumps([missing, rows[1]]))
        text = json.dumps(rows)
        texts.append(text.replace('"maxInflight": 256', '"maxInflight": 256, "maxInflight": 256', 1))
        for field in module.WORKER_PROFILE_FIELDS:
            setting = module.WORKER_PROFILE_FIELDS[field]
            for value in (True, "16", None, 0, module.NUMERIC_ENV["room"][setting] + 1, 1.5, float("nan")):
                texts.append(json.dumps([dict(rows[0], **{field: value}), rows[1]]))
        texts.append(json.dumps([dict(rows[0], computeThreads=1), rows[1]]))
        for index, text in enumerate(texts):
            with self.subTest(case=index), patch.object(module.subprocess, "Popen") as spawn:
                with self.assertRaises(module.ConfigurationError) as caught:
                    module.configuration(args, dict(self.environment, ARENA_ROOM_WORKER_PROFILES=text))
                self.assertEqual(str(caught.exception), "invalid ARENA_ROOM_WORKER_PROFILES")
                for secret in self.secret_values:
                    self.assertNotIn(secret, str(caught.exception))
                spawn.assert_not_called()
        self.assertFalse(self.launchers)

    def test_capacity_profile_count_and_utf8_byte_bounds_match_cpp(self):
        module = self.operations_module()
        names = ["room-" + str(index) for index in range(128)]
        # C++ profiles permit 128 rows; the launcher still caps physical nodes at 16.
        text = json.dumps(self.capacity_profiles(names, inflight=32))
        with patch.object(module.subprocess, "Popen") as spawn:
            self.assertEqual(module.worker_profiles(text, names), text)
            with self.assertRaises(module.ConfigurationError):
                module.worker_profiles(json.dumps(self.capacity_profiles(names + ["room-extra"], inflight=1)),
                                       names + ["room-extra"])
            with self.assertRaises(module.ConfigurationError):
                module.worker_profiles(json.dumps(self.capacity_profiles(names, inflight=33)), names)
            base = json.dumps(self.capacity_profiles())
            boundary = base + " " * (65536 - len(base.encode()))
            args = module.arguments(self.command()[2:])
            configured = module.configuration(args, dict(self.environment, ARENA_ROOM_WORKER_PROFILES=boundary))
            lobby = next(child for child in configured.specs if child.role == "lobby")
            self.assertEqual(lobby.environment["ARENA_ROOM_WORKER_PROFILES"], boundary)
            with self.assertRaises(module.ConfigurationError):
                module.worker_profiles(boundary + " ", ("room-a", "room-b"))
            spawn.assert_not_called()
        self.assertFalse(self.launchers)

    def test_optional_operations_token_configuration_is_lobby_only_and_absent_compatible(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        original = module.configuration(args, self.environment)
        original_children = {spec.role: spec for spec in original.specs}
        for child in original_children.values():
            self.assertNotIn("ARENA_OPERATIONS_TOKEN", child.environment)
        # Exact accepted byte boundaries; neither changes existing role settings.
        for token in ("operations-" + "x" * 21, "operations-" + "x" * 245):
            self.secret_values.append(token)
            with self.subTest(token_bytes=len(token.encode())):
                configured = module.configuration(args, dict(self.environment, ARENA_OPERATIONS_TOKEN=token))
                for child in configured.specs:
                    expected = dict(original_children[child.role].environment)
                    if child.role == "lobby":
                        expected["ARENA_OPERATIONS_TOKEN"] = token
                    self.assertEqual(child.environment, expected)
                    self.assertEqual(child.command, original_children[child.role].command)
                    self.assertFalse(any(token in argument for argument in child.command))
                    self.assertNotIn(token, repr(child))
                self.assertNotIn(token, repr(configured))
                self.assertEqual(configured.ports, original.ports)

    def test_optional_operations_token_invalid_configuration_never_echoes_value(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        cases = (("none", None), ("non-string", 7), ("empty", ""),
                 ("short", "x" * 31), ("long", "x" * 257),
                 ("newline", "x" * 31 + "\n"), ("nul", "x" * 31 + "\0"),
                 ("del", "x" * 31 + "\x7f"))
        for label, token in cases:
            with self.subTest(kind=label):
                with self.assertRaises(module.ConfigurationError) as caught:
                    module.configuration(args, dict(self.environment, ARENA_OPERATIONS_TOKEN=token))
                self.assertIn("ARENA_OPERATIONS_TOKEN", str(caught.exception))
                if isinstance(token, str) and token:
                    self.assertNotIn(token, str(caught.exception))

    def test_optional_operations_token_conflicts_keep_existing_error_classification(self):
        module = self.operations_module()
        args = module.arguments(self.command()[2:])
        for name in (*module.TOKENS, "ARENA_JWT_KEY"):
            with self.subTest(conflicting_name=name):
                with self.assertRaises(module.ConfigurationError) as caught:
                    module.configuration(args, dict(self.environment,
                        ARENA_OPERATIONS_TOKEN=self.environment[name]))
                self.assertEqual(str(caught.exception), "role credentials and signer key must differ")
                self.assertNotIn(self.environment[name], str(caught.exception))

    def test_optional_operations_token_survives_lobby_reload_restart_without_leaking(self):
        token = secrets.token_hex(32)
        self.secret_values.append(token)
        environment = dict(self.environment, ARENA_OPERATIONS_TOKEN=token)
        runtime = self.root / "operations-runtime.json"
        runtime.write_text("{}")
        process = self.start(extra=("--lobby-runtime-config", str(runtime)), environment=environment)
        self.ready(process)
        pids = self.initial_pids()
        process.send_signal(signal.SIGHUP)
        self.until(lambda: any(row["event"] == "reload" for row in self.fixture_rows("lobby")))
        os.kill(pids["lobby"], signal.SIGKILL)
        self.until(lambda: any(row["event"] == "recovered" and row.get("role") == "lobby"
                               for row in self.rows()))
        self.assert_bystanders_alive(pids, {"lobby"})
        for role in ROLES:
            environments = [row for row in self.fixture_rows(role) if row["event"] == "environment"]
            self.assertEqual(len(environments), 2 if role == "lobby" else 1)
            for row in environments:
                self.assertEqual("ARENA_OPERATIONS_TOKEN" in row["names"], role == "lobby")
        self.stop(process)
        self.assert_private_and_redacted()
        for path in self.state.rglob("*"):
            if path.is_file():
                self.assertNotIn(token.encode(), path.read_bytes())

    def test_optional_operations_token_rejection_starts_no_child_and_stays_redacted(self):
        cases = (("short", "x" * 31), ("long", "x" * 257),
                 ("newline", "x" * 31 + "\n"),
                 ("conflicting-signer", self.environment["ARENA_JWT_KEY"]))
        for label, token in cases:
            self.secret_values.append(token)
            with self.subTest(kind=label):
                process = self.start(environment=dict(self.environment, ARENA_OPERATIONS_TOKEN=token))
                self.assertEqual(process.wait(timeout=4), 2)
                self.assertFalse(any(row["event"] == "started" for row in self.rows()))
                text = self.output.read_text()
                for value in self.secret_values:
                    self.assertNotIn(value, text)
                expected = ("role credentials and signer key must differ" if label == "conflicting-signer"
                            else "ARENA_OPERATIONS_TOKEN")
                self.assertIn(expected, text)

    def test_public_log_directory_is_rejected_without_chmod_or_children(self):
        self.logs.mkdir()
        self.logs.chmod(0o755)
        process = self.start()
        self.assertEqual(process.wait(timeout=4), 2)
        self.assertEqual(stat.S_IMODE(self.logs.stat().st_mode), 0o755)
        self.assertFalse(any(row["event"] == "started" for row in self.rows()))


class RestartBudgetTest(unittest.TestCase):
    """Deterministic owner-loop contracts; no processes, sockets, or real waits."""
    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "arena_supervisor_budget_contract", ROOT / "tools/runtime/RunServices.py")
        self.module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.module
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(self.module)
        self.now = 100.0
        clock = SimpleNamespace(monotonic=lambda: self.now, time_ns=lambda: 1,
                                sleep=Mock(side_effect=AssertionError("real wait in policy test")))
        clock_patch = patch.object(self.module, "time", clock)
        clock_patch.start(); self.addCleanup(clock_patch.stop)
        self.select = Mock(return_value=([], [], []))
        selector_patch = patch.object(self.module, "select", SimpleNamespace(select=self.select))
        selector_patch.start(); self.addCleanup(selector_patch.stop)
        probe_patch = patch.object(self.module, "HealthProbe", side_effect=lambda *_:
                                   SimpleNamespace(result=True, close=Mock()))
        probe_patch.start(); self.addCleanup(probe_patch.stop)
        health_patch = patch.object(self.module, "health_ready", return_value=True)
        health_patch.start(); self.addCleanup(health_patch.stop)
        specs = tuple(self.module.ChildSpec(role, "room" if role.startswith("room-") else role,
                                           role, (), {}, 1, False) for role in ROLES)
        self.settings = SimpleNamespace(specs=specs, restart_attempts=1000,
                                        restart_backoff_base=.01, restart_backoff_max=.05,
                                        startup_timeout=2, probe_timeout=.1)
        self.supervisor = self.module.Supervisor(self.settings)
        self.supervisor.events = io.StringIO()
        self.supervisor.stdout_open = False
        self.supervisor.jitter = SimpleNamespace(uniform=lambda *_: 0)
        self.supervisor.spawn = Mock(side_effect=self.spawn)
        self.supervisor.running = True

    def spawn(self, spec, attempt):
        process = SimpleNamespace(pid=100 + len(self.supervisor.children), poll=lambda: None)
        child = self.module.Child(spec, process, attempt)
        self.supervisor.children.append(child)
        self.supervisor.roles[spec.role].child = child
        return child

    def rows(self, event):
        return [row for row in map(json.loads, self.supervisor.events.getvalue().splitlines())
                if row["event"] == event]

    def schedule_all(self):
        for role in self.supervisor.roles.values():
            self.supervisor.schedule_restart(role, self.now)

    def test_shared_cross_role_limit_defers_sixth_without_consuming_lifetime(self):
        self.schedule_all()
        self.supervisor.monitor()
        self.assertEqual(self.supervisor.spawn.call_count, 5)
        deferred = self.supervisor.roles["gateway"]
        self.assertEqual((deferred.phase, deferred.due, deferred.attempts), ("backoff", 160, 0))
        self.assertEqual(len(self.rows("restart_budget_deferred")), 1)
        self.assertIn("storage", [row["role"] for row in self.rows("restart_budget_admitted")])
        # Existing probes complete while another role waits for a global slot.
        for _ in range(20):
            self.supervisor.monitor()
        self.assertEqual(sum(role.phase == "healthy" for role in self.supervisor.roles.values()), 5)
        self.assertEqual(len(self.rows("restart_budget_deferred")), 1)
        self.now = 159.999
        self.supervisor.monitor()
        self.assertEqual(self.supervisor.spawn.call_count, 5)
        self.now = 160.0
        self.supervisor.monitor()
        self.assertEqual(self.supervisor.spawn.call_count, 6)
        self.assertEqual(deferred.attempts, 1)
        self.assertEqual(self.rows("restart_budget_admitted")[-1]["window_used"], 1)

    def test_exact_rolling_boundary_expires_only_the_oldest_slot(self):
        budget = self.module.RestartBudget()
        for now in range(100, 105):
            self.assertIsNone(budget.admit(now))
        self.assertEqual(budget.admit(159.999), 160)
        self.assertIsNone(budget.admit(160))
        self.assertEqual(budget.admit(160), 161)
        self.assertIsNone(budget.admit(161))
        self.assertEqual(budget.admit(161), 162)
        self.assertEqual(len(budget.admissions), 5)
        self.assertIsNone(budget.admit(1000))
        self.assertEqual(len(budget.admissions), 1)

    def test_failed_spawns_consume_shared_slots_and_do_not_spin_or_charge_deferrals(self):
        self.supervisor.spawn.side_effect = OSError("injected spawn failure")
        self.schedule_all()
        self.supervisor.monitor()
        self.assertEqual(self.supervisor.spawn.call_count, 5)
        self.assertEqual(len(self.rows("restart_spawn_failed")), 5)
        # Failed roles can retry, but all six now wait for the same rolling window.
        self.supervisor.monitor()
        count = len(self.rows("restart_budget_deferred"))
        for _ in range(20):
            self.supervisor.monitor()
        self.assertEqual(self.supervisor.spawn.call_count, 5)
        self.assertEqual(len(self.rows("restart_budget_deferred")), count)
        self.assertEqual([role.attempts for role in self.supervisor.roles.values()], [1]*5 + [0])
        self.now = 160
        self.supervisor.monitor()
        self.assertEqual(self.supervisor.spawn.call_count, 10)

    def test_initial_startup_is_exempt_and_healthy_recovery_does_not_reset_lifetime(self):
        self.supervisor.running = False
        for spec in self.settings.specs:
            self.supervisor.start(spec)
        self.assertEqual(self.supervisor.spawn.call_count, 6)
        self.assertFalse(self.supervisor.restart_budget.admissions)
        self.assertFalse(self.rows("restart_budget_admitted"))
        self.supervisor.running = True
        role = self.supervisor.roles["auth"]
        self.settings.restart_attempts = 1
        self.supervisor.schedule_restart(role, self.now)
        self.supervisor.monitor()
        self.supervisor.monitor()
        self.assertEqual((role.phase, role.attempts), ("healthy", 1))
        self.supervisor.schedule_restart(role, self.now)
        self.assertEqual(role.phase, "degraded")
        self.assertEqual(len(self.supervisor.restart_budget.admissions), 1)
        # A zero lifetime budget cannot consume even the first global slot.
        self.settings.restart_attempts = 0
        self.supervisor.schedule_restart(self.supervisor.roles["lobby"], self.now)
        self.assertEqual(self.supervisor.roles["lobby"].phase, "degraded")
        self.assertEqual(len(self.supervisor.restart_budget.admissions), 1)

    def test_thousandth_lifetime_attempt_is_capped_finite_and_final(self):
        role = self.supervisor.roles["auth"]
        role.attempts = 999
        self.supervisor.jitter = SimpleNamespace(uniform=lambda low, high: high)
        self.supervisor.schedule_restart(role, self.now)
        schedule = self.rows("restart_scheduled")[-1]
        self.assertEqual(schedule["backoff_cap_ms"], 50)
        self.assertEqual(schedule["backoff_ms"], 50)
        self.assertEqual(role.due, 100.05)
        self.assertEqual(role.attempts, 999)
        self.now = role.due
        self.supervisor.monitor()
        self.supervisor.spawn.assert_called_once_with(role.spec, 1000)
        self.assertEqual(role.attempts, 1000)
        self.assertEqual(len(self.rows("restart_budget_admitted")), 1)
        self.supervisor.monitor()
        self.assertEqual((role.phase, role.attempts), ("healthy", 1000))
        self.supervisor.schedule_restart(role, self.now)
        self.supervisor.monitor()
        self.assertEqual((role.phase, role.attempts), ("degraded", 1000))
        self.assertEqual(self.supervisor.spawn.call_count, 1)
        self.assertEqual(len(self.rows("restart_budget_admitted")), 1)

    def test_stop_interrupts_deferred_roles_without_wait_or_extra_admission(self):
        self.schedule_all()
        self.supervisor.monitor()
        selected = self.select.call_count
        self.supervisor.signal(signal.SIGTERM, None)
        with self.assertRaises(self.module.StopRequested):
            self.supervisor.monitor()
        self.assertEqual(self.select.call_count, selected)
        self.assertEqual(self.supervisor.spawn.call_count, 5)

    def test_lifecycle_events_record_monotonic_time(self):
        self.supervisor.emit("first")
        self.now = 101.25
        self.supervisor.emit("second")
        self.assertEqual(self.rows("first")[0]["monotonic_seconds"], 100)
        self.assertEqual(self.rows("second")[0]["monotonic_seconds"], 101.25)


class ObservationConfigurationTest(unittest.TestCase):
    """Pure configuration only: no inherited socket setup or child fixture."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="arena-observation-config-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo, self.build = self.root / "repo", self.root / "build"
        storage = self.repo / "services/storage/server.py"
        storage.parent.mkdir(parents=True)
        storage.write_text("# never executed\n")
        for relative in ("services/auth/ArenaAuth", "services/lobby/ArenaLobby",
                         "services/gateway/app/ArenaServer", "services/room/worker/ArenaRoom"):
            path = self.build / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# never executed\n")
            path.chmod(0o700)
        descriptor = self.build / "shared/generated/rpc.desc"
        descriptor.parent.mkdir(parents=True)
        descriptor.write_bytes(b"configuration-only descriptor")
        self.module = ServiceSupervisorTest.operations_module(self)
        self.args = self.module.arguments(["--repo-root", str(self.repo), "--build-dir", str(self.build),
            "--python", sys.executable, "--state-dir", str(self.root / "state"),
            "--log-dir", str(self.root / "logs")])
        self.environment = {name: "role-" + str(index) + "-" + "x" * 48
                            for index, name in enumerate((*self.module.TOKENS, "ARENA_JWT_KEY"))}
        self.environment.update(PGHOST="/unused/private/socket", PGPORT="5432",
                                PGDATABASE="unused_private_db", PGUSER="unused_private_owner")
        self.operations_token = "operations-" + "z" * 48
        self.directory = self.root / "reports"
        self.directory.mkdir(mode=0o700)
        for module, name in ((self.module.subprocess, "Popen"), (self.module.socket, "socket")):
            guard = patch.object(module, name, side_effect=AssertionError("configuration must not spawn or bind"))
            self.addCleanup(guard.stop)
            guard.start()

    def observation(self):
        return {"ARENA_NORMAL_ACK_CAPTURE": "1", "ARENA_NORMAL_ACK_OPERATIONS_PORT": "49999",
                "ARENA_NORMAL_ACK_REPORT_DIR": str(self.directory), "ARENA_NORMAL_ACK_RUN_NONCE": "a" * 32,
                "ARENA_NORMAL_ACK_SOURCE_PIN": "b" * 64}

    def configured(self, values):
        return self.module.configuration(self.args, dict(self.environment,
            ARENA_OPERATIONS_TOKEN=self.operations_token, **values))

    def test_observation_has_literal_five_keys_and_only_lobby_owns_them(self):
        names = ("ARENA_NORMAL_ACK_CAPTURE", "ARENA_NORMAL_ACK_OPERATIONS_PORT",
                 "ARENA_NORMAL_ACK_REPORT_DIR", "ARENA_NORMAL_ACK_RUN_NONCE", "ARENA_NORMAL_ACK_SOURCE_PIN")
        self.assertEqual(self.module.OBSERVATION_ENV, names)
        self.assertFalse(set(names) & set().union(*(set(row) for row in self.module.NUMERIC_ENV.values())))
        original, changed = self.configured({}), self.configured(self.observation())
        before = {child.role: child for child in original.specs}
        self.assertEqual(tuple(child.role for child in changed.specs), ROLES)
        for child in changed.specs:
            expected = dict(before[child.role].environment)
            self.assertTrue(all(name not in expected for name in names))
            if child.role == "lobby":
                expected.update(self.observation())
                self.assertEqual(child.environment["ARENA_OPERATIONS_TOKEN"], self.operations_token)
            else:
                self.assertNotIn("ARENA_OPERATIONS_TOKEN", child.environment)
            self.assertEqual(child.environment, expected)
            self.assertEqual(child.command, before[child.role].command)
        self.assertEqual(changed.ports, (*original.ports, 49999))

    def test_disabled_observation_preserves_absence_and_ignores_unused_private_values(self):
        original = self.configured({})
        unused = dict(self.observation(), ARENA_NORMAL_ACK_OPERATIONS_PORT="invalid",
                      ARENA_NORMAL_ACK_REPORT_DIR="not/absolute", ARENA_NORMAL_ACK_RUN_NONCE="UPPERCASE",
                      ARENA_NORMAL_ACK_SOURCE_PIN="")
        unused.pop("ARENA_NORMAL_ACK_CAPTURE")
        ignored = self.configured(unused)
        self.assertEqual(ignored.specs, original.specs)
        self.assertEqual(ignored.ports, original.ports)
        for capture in ("0", "0000000000"):
            changed = self.configured(dict(unused, ARENA_NORMAL_ACK_CAPTURE=capture))
            for child in changed.specs:
                expected = dict(next(row for row in original.specs if row.role == child.role).environment)
                if child.role == "lobby":
                    expected["ARENA_NORMAL_ACK_CAPTURE"] = capture
                self.assertEqual(child.environment, expected)
            self.assertEqual(changed.ports, original.ports)

    def test_capture_and_port_grammar_match_finite_cpp_numeric_parser(self):
        for name, invalid in (("ARENA_NORMAL_ACK_CAPTURE", ("", "-1", "+1", "2", "true", " 1", "1 ", "１", "0" * 11, 1, None)),
                              ("ARENA_NORMAL_ACK_OPERATIONS_PORT", ("", "0", "65536", "-1", "+1", " 1", "１", "1.0", "0" * 11, 1, None))):
            for value in invalid:
                with self.subTest(name=name, value=value), self.assertRaisesRegex(self.module.ConfigurationError, name):
                    self.configured(dict(self.observation(), **{name: value}))
        accepted = dict(self.observation(), ARENA_NORMAL_ACK_CAPTURE="01", ARENA_NORMAL_ACK_OPERATIONS_PORT="0000049999")
        plan = self.configured(accepted)
        self.assertEqual(plan.specs[-2].environment["ARENA_NORMAL_ACK_CAPTURE"], "01")
        self.assertEqual(plan.ports[-1], 49999)

    def test_observation_port_rejects_every_role_and_health_collision(self):
        original = self.configured({})
        self.assertEqual(len(original.ports), 13)
        for port in original.ports:
            with self.subTest(port=port), self.assertRaisesRegex(self.module.ConfigurationError, "overlap"):
                self.configured(dict(self.observation(), ARENA_NORMAL_ACK_OPERATIONS_PORT=str(port)))

    def test_observation_requires_existing_distinct_operations_credential(self):
        with self.assertRaisesRegex(self.module.ConfigurationError, "ARENA_OPERATIONS_TOKEN"):
            self.module.configuration(self.args, dict(self.environment, **self.observation()))
        for token in (self.environment["ARENA_JWT_KEY"], self.environment["ARENA_LOBBY_TOKEN"]):
            with self.subTest(token=token), self.assertRaisesRegex(self.module.ConfigurationError, "must differ"):
                self.module.configuration(self.args, dict(self.environment, ARENA_OPERATIONS_TOKEN=token,
                                                          **self.observation()))

    def test_observation_hex_bindings_are_exact_lowercase_nonzero(self):
        for name, length in (("ARENA_NORMAL_ACK_RUN_NONCE", 32), ("ARENA_NORMAL_ACK_SOURCE_PIN", 64)):
            for value in (None, "", "0" * length, "A" * length, "g" * length, "a" * (length - 1), "a" * (length + 1)):
                with self.subTest(name=name, value=value), self.assertRaisesRegex(self.module.ConfigurationError, name):
                    self.configured(dict(self.observation(), **{name: value}))

    def test_observation_directory_is_existing_canonical_owned_exact_0700(self):
        link = self.root / "alias"
        link.symlink_to(self.directory, target_is_directory=True)
        invalid = ("relative", str(self.root / "missing"), str(self.directory) + "/",
                   str(self.root) + "/./reports", str(link), "/" + "a" * 4096, str(self.directory) + "\x7f")
        for value in invalid:
            with self.subTest(value=value), self.assertRaisesRegex(self.module.ConfigurationError, "ARENA_NORMAL_ACK_REPORT_DIR"):
                self.configured(dict(self.observation(), ARENA_NORMAL_ACK_REPORT_DIR=value))
        for mode in (0o755, 0o1700):
            self.directory.chmod(mode)
            with self.assertRaisesRegex(self.module.ConfigurationError, "ARENA_NORMAL_ACK_REPORT_DIR"):
                self.configured(self.observation())
        self.directory.chmod(0o700)
        owner = self.directory.stat().st_uid
        with patch.object(self.module.os, "geteuid", return_value=owner + 1), \
             self.assertRaisesRegex(self.module.ConfigurationError, "ARENA_NORMAL_ACK_REPORT_DIR"):
            self.configured(self.observation())
        self.assertNotIn(str(self.directory), repr(self.configured(self.observation())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    options = parser.parse_args()
    ROOT = options.repo_root.resolve()
    sys.dont_write_bytecode = True
    unittest.main(argv=[sys.argv[0]], verbosity=2)

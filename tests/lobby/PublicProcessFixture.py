#!/usr/bin/env python3
"""No-fault ownership fixture for production six-role public-flow controllers.

This helper prepares private PostgreSQL and accounts, then delegates every service
process to RunServices.py. It does not run a journey, inject faults, produce HOT
traffic, arm an ACK observer, or decide a latency/RSS acceptance gate.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from types import MappingProxyType, ModuleType

ROLES = ("storage", "auth", "room-a", "room-b", "lobby", "gateway")
SERVICES = ("storage", "auth", "lobby", "gateway")
PLAYER_COUNT = 2002
MAX_LOG = 4 * 1024 * 1024
MAX_TOTAL_LOG = 32 * 1024 * 1024
MEASUREMENT_LOG = 3 * 1024 * 1024 * 1024
MEASUREMENT_TOTAL_LOG = 4 * 1024 * 1024 * 1024
MAX_LOG_FILES = 24
DATABASE = "arena_day35_fixture"
TOKEN_NAMES = ("ARENA_STORAGE_AUTH_TOKEN", "ARENA_STORAGE_LOBBY_TOKEN",
               "ARENA_AUTH_TOKEN", "ARENA_LOBBY_TOKEN", "ARENA_ROOM_TOKEN",
               "ARENA_JWT_KEY", "ARENA_OPERATIONS_TOKEN")
OBSERVATION_ENV = ("ARENA_NORMAL_ACK_CAPTURE", "ARENA_NORMAL_ACK_OPERATIONS_PORT",
                   "ARENA_NORMAL_ACK_REPORT_DIR", "ARENA_NORMAL_ACK_RUN_NONCE",
                   "ARENA_NORMAL_ACK_SOURCE_PIN")


class FixtureError(RuntimeError):
    """Carries a fixed diagnostic, never raw credentials or DB exception text."""


def require(condition, message):
    if not condition:
        raise FixtureError(message)


def private_file(path):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    return os.fdopen(descriptor, "w", encoding="utf-8")


def bounded_bytes(path, maximum=MAX_LOG):
    with path.open("rb") as stream:
        value = stream.read(maximum + 1)
    require(len(value) <= maximum, "fixture artifact exceeds its read bound")
    return value


def fault_event(row):
    event = str(row.get("event", ""))
    return event.startswith("restart") or event in {
        "forced_kill", "join_timeout", "degraded", "failure", "unexpected_exit",
        "readiness_timeout", "recovered"}


def process_details(pid):
    root = Path("/proc") / str(pid)
    command = bounded_bytes(root / "cmdline", 16384).split(b"\0")
    require(command[-1] == b"" and len(command) <= 129, "invalid process command evidence")
    return dict(executable=os.readlink(root / "exe"), cwd=os.readlink(root / "cwd"),
                command=tuple(os.fsdecode(part) for part in command[:-1]))


def file_digest(path, maximum=512 * 1024 * 1024):
    require(path.is_file() and path.stat().st_size <= maximum, "invalid pinned artifact size")
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(128 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


@dataclass(frozen=True)
class FileIdentity:
    device: int
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: int


def file_identity(path):
    value = path.stat()
    return FileIdentity(value.st_dev, value.st_ino, value.st_size,
                        value.st_mtime_ns, value.st_ctime_ns)


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    birth: int
    parent: int
    group: int
    session: int
    state: str


def process_identity(pid):
    """Read Linux stat fields without assuming comm contains no spaces or ')'."""
    raw = bounded_bytes(Path("/proc") / str(pid) / "stat", 4096).decode()
    fields = raw[raw.rfind(")") + 2:].split()
    return ProcessIdentity(pid, int(fields[19]), int(fields[1]), int(fields[2]),
                           int(fields[3]), fields[0])


def group_members(identity):
    """Inspect a bounded Linux inventory; never signal a discovered descendant."""
    members = []
    visited = 0
    for entry in Path("/proc").iterdir():
        if not entry.name.isascii() or not entry.name.isdecimal():
            continue
        visited += 1
        require(visited <= 65536, "process inventory exceeds fixture inspection bound")
        try:
            current = process_identity(int(entry.name))
        except (FileNotFoundError, ProcessLookupError):
            continue
        if current.group == identity.group or current.session == identity.session:
            members.append(current)
    return tuple(members)


@dataclass(frozen=True)
class FixtureConfig:
    repository: Path
    build: Path
    python: Path
    pg_bin: Path
    root: Path
    source_commit: str
    source_pins: dict
    artifact_pins: dict
    ports: dict
    capacity_environment: dict = field(default_factory=dict)
    pg_share: Path | None = None
    pg_lib: Path | None = None
    startup_timeout: float = 15
    stop_timeout: float = 10
    max_run_seconds: float = 240
    observation_environment: dict = field(default_factory=dict)
    storage_workers: int = 4
    public_measurement_logs: bool = False
    input_mux_enabled: bool = False

    def input_mux_environment(self):
        """Derive the private endpoint only from explicit fixture-owned ports."""
        port_name, window_name = "ARENA_LOBBY_INPUT_MUX_PORT", "ARENA_LOBBY_INPUT_MUX_WINDOW"
        result_name = "ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW"
        require(type(self.input_mux_enabled) is bool, "invalid fixture input mux opt-in")
        require(port_name not in self.capacity_environment,
                "fixture input mux endpoint must come from owned ports")
        if not self.input_mux_enabled:
            require("lobby-input-mux" not in self.ports and
                    window_name not in self.capacity_environment and
                    result_name not in self.capacity_environment,
                    "fixture input mux settings require explicit opt-in")
            return {}
        expected = set(ROLES) | {role + "-health" for role in ROLES} | {
            "gateway-ws", "lobby-input-mux"}
        require(set(self.ports) == expected and
                all(type(port) is int and 0 < port <= 65535 for port in self.ports.values()) and
                len(set(self.ports.values())) == len(expected),
                "invalid or overlapping private input mux ports")
        window = self.capacity_environment.get(window_name, "16")
        require(isinstance(window, str) and window.isascii() and window.isdecimal() and
                len(window) <= 10 and 1 <= int(window) <= 1024,
                "invalid " + window_name)
        settings = {port_name: str(self.ports["lobby-input-mux"]), window_name: str(int(window))}
        if result_name in self.capacity_environment:
            result_window = self.capacity_environment[result_name]
            require(isinstance(result_window, str) and result_window.isascii() and
                    result_window.isdecimal() and len(result_window) <= 10 and
                    1 <= int(result_window) < int(window), "invalid " + result_name)
            settings[result_name] = str(int(result_window))
        return settings

    @property
    def log_file_limit_bytes(self):
        return MEASUREMENT_LOG if self.public_measurement_logs else MAX_LOG

    @property
    def log_total_limit_bytes(self):
        return MEASUREMENT_TOTAL_LOG if self.public_measurement_logs else MAX_TOTAL_LOG

    def __post_init__(self):
        require(type(self.public_measurement_logs) is bool, "invalid fixture log profile")
        require(type(self.storage_workers) is int and 1 <= self.storage_workers <= 16,
                "invalid fixture Storage worker bound")
        for name in ("repository", "build", "python", "pg_bin", "root"):
            require(getattr(self, name).is_absolute(), "fixture paths must be absolute")
        for name in ("source_pins", "artifact_pins", "ports", "capacity_environment",
                     "observation_environment"):
            object.__setattr__(self, name, MappingProxyType(dict(getattr(self, name))))
        require(set(self.observation_environment) <= set(OBSERVATION_ENV),
                "fixture observation settings cannot replace credentials or endpoints")
        self.input_mux_environment()


@dataclass(frozen=True)
class SeedAccount:
    player_id: int
    account_name: str


@dataclass(frozen=True)
class SeedCredentials:
    accounts: tuple
    password: str = field(repr=False)


def seed_players(connection, nonce, password):
    """Test-only parameterized setup; business operations still use public RPC."""
    require(re.fullmatch(r"[0-9a-f]{32}", nonce) is not None, "invalid fixture nonce")
    salt = secrets.token_bytes(16)
    digest = "$arena-pbkdf2-sha256$100000$" + salt.hex() + "$" + hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt, 100000).hex()
    accounts = tuple(SeedAccount(index + 1, "d35_" + nonce + "_" + str(index + 1))
                     for index in range(PLAYER_COUNT))
    with connection.transaction():
        with connection.cursor() as cursor:
            cursor.executemany("INSERT INTO arena.account "
                "(account_id,account_name,password_digest) VALUES (%s,%s,%s)",
                [(row.player_id, row.account_name, digest) for row in accounts])
            cursor.executemany("INSERT INTO arena.player "
                "(player_id,account_id,display_name,mmr) VALUES (%s,%s,%s,%s)",
                [(row.player_id, row.player_id, row.account_name, 1500) for row in accounts])
            cursor.execute("SELECT (SELECT count(*) FROM arena.account),"
                           "(SELECT count(*) FROM arena.player)")
            require(tuple(cursor.fetchone()) == (2002, 2002), "private seed cardinality mismatch")
    return SeedCredentials(accounts, password)


class PublicProcessFixture:
    """One run, one foreground PG owner, one production six-role launcher.

    Polling bounds log reads, file counts and observed bytes; these thresholds
    are not instantaneous filesystem quotas. snapshot() must be called by the
    later controller between bounded phases. No whole-RSS/SLO verdict is made.
    """
    max_run_limit_seconds = 600

    def __init__(self, config, *, popen=subprocess.Popen, connect=None,
                 inspect=process_identity, details=process_details, groups=group_members,
                 monotonic=time.monotonic, sleep=time.sleep):
        self.config = config
        self._popen, self._connect, self._inspect = popen, connect, inspect
        self._details = details
        self._groups = groups
        self._now, self._sleep = monotonic, sleep
        self._base_environment = MappingProxyType({name: os.environ[name]
            for name in ("PATH", "LANG", "LC_ALL", "TZ") if name in os.environ})
        self._bindings = {}
        self.attestation_failed = False
        self.nonce = secrets.token_hex(16)
        self.tokens = MappingProxyType({name: secrets.token_hex(32) for name in TOKEN_NAMES})
        self.password = secrets.token_hex(24)
        self.owned = []
        self.postgres = self.launcher = None
        self.roles = {}
        self.seed = None
        self.prepared = self.started = self.closed = False
        self.root_owned = False
        self.started_at = None
        self.manifest_serial = 0
        self.launcher_plan = None
        self.manifest = {"schema": 1, "scope": "fixture-only; no load or SLO verdict",
                         "storage_workers": config.storage_workers,
                         "nonce": self.nonce, "source_commit": config.source_commit,
                         "source_pins": dict(config.source_pins),
                         "artifact_pins": dict(config.artifact_pins), "processes": []}
        if config.input_mux_enabled:
            mux = config.input_mux_environment()
            self.manifest["lobby_input_mux"] = dict(
                port=int(mux["ARENA_LOBBY_INPUT_MUX_PORT"]),
                window=int(mux["ARENA_LOBBY_INPUT_MUX_WINDOW"]))
            if "ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW" in mux:
                self.manifest["lobby_input_mux"]["result_window"] = int(
                    mux["ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW"])

    @property
    def logs(self):
        return self.config.root / "logs"

    def environment(self, database=DATABASE):
        result = dict(self._base_environment)
        result.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1", LC_ALL="C", TZ="UTC",
                      PGHOST=str(self.config.root / "socket"), PGPORT="5432",
                      PGUSER="arena_test", PGDATABASE=database, PGCONNECT_TIMEOUT="2",
                      PG_BIN=str(self.config.pg_bin),
                      PGAPPNAME="arena-day35-fixture")
        if self.config.pg_lib is not None:
            result["LD_LIBRARY_PATH"] = str(self.config.pg_lib)
        return result

    def _spawn(self, role, command, environment):
        require(self.root_owned, "spawn log directory is not fixture-owned")
        if role in ("launcher", "postgres"):
            require(getattr(self, role) is None, "primary owner may start only once")
        command = tuple(map(str, command))
        log = self.logs / (role + ".log")
        with private_file(log) as output:
            process = self._popen(command, cwd=self.config.repository,
                env=environment, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                close_fds=True, start_new_session=True)
        # Retain the Popen even if /proc evidence is unavailable; close will reap
        # an already-exited child, but will never signal an unverified identity.
        owned = {"role": role, "process": process, "identity": None, "log": log}
        self.owned.append(owned)
        record = dict(role=role, pid=process.pid, identity_status="pending")
        self.manifest["processes"].append(record)
        # Register primary owners before fallible /proc evidence collection.
        # An inspection failure must leave close() aware of the live launcher.
        if role in ("launcher", "postgres"):
            setattr(self, role, owned)
        identity = self._inspect(process.pid)
        require(identity.parent == os.getpid() and identity.group == process.pid and
                identity.session == process.pid and
                (role not in ("launcher", "postgres") or identity.state != "Z"),
                "spawned owner identity is not private and live")
        owned["identity"] = identity
        record.update(identity.__dict__, identity_status="verified")
        if role in ("launcher", "postgres"):
            for attempt in range(3):
                details = self._read_process_details(identity.pid, stage="initial_spawn")
                # PostgreSQL can enter its private data directory during startup.
                cwd = self.config.repository
                actual_cwd = Path(details["cwd"]).resolve()
                if role == "postgres" and actual_cwd == (self.config.root / "data").resolve():
                    cwd = self.config.root / "data"
                # /proc can expose the new executable before argv is visible.
                # Only re-read a matching executable and cwd on the same live child.
                if (details["command"] or attempt == 2 or actual_cwd != cwd.resolve() or
                        Path(details["executable"]).resolve() != Path(command[0]).resolve()):
                    break
                self._sleep(.001)
                self._require_live_identity(identity)
            self._require_process_details(details, command, cwd=cwd, stage="initial_spawn")
            owned["details"] = details
            self.manifest.setdefault("owner_runtime", {})[role] = dict(
                executable=details["executable"], command=list(details["command"]), cwd=details["cwd"])
        return owned

    def _signal(self, owned, number):
        if owned["process"].poll() is not None:
            return
        expected = owned["identity"]
        require(expected is not None, "refusing signal without original birth evidence")
        actual = self._inspect(expected.pid)
        require((actual.birth, actual.group, actual.session) ==
                (expected.birth, expected.group, expected.session),
                "refusing signal to changed process identity")
        owned["process"].send_signal(number)

    def _tool(self, name, command, environment, timeout):
        owned = self._spawn(name, command, environment)
        try:
            code = owned["process"].wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._signal(owned, signal.SIGTERM)
            owned["process"].wait(timeout=5)
            raise FixtureError("fixture setup tool exceeded deadline") from None
        require(code == 0, "fixture setup tool failed")
        return bounded_bytes(owned["log"])

    def _connection(self, database=DATABASE):
        connect = self._connect
        if connect is None:
            import psycopg
            connect = psycopg.connect
        return connect(host=str(self.config.root / "socket"), port=5432,
                       dbname=database, user="arena_test", connect_timeout=1,
                       autocommit=True, application_name="arena-day35-fixture")

    def _record_process_failure(self, stage, category, error=None, **summary):
        # Diagnostics cannot change ownership, admission or the original error.
        try:
            manifest = getattr(self, "manifest", None)
            if not getattr(self, "root_owned", False) or not isinstance(manifest, dict):
                return
            number = getattr(error, "errno", None)
            number = number if type(number) is int and 0 <= number <= 4095 else None
            record = dict(stage=stage if stage in ("initial_spawn", "live_capture") else "live_capture",
                          category=category, errno=number)
            record.update(summary)
            manifest.setdefault("process_attestation_failure", record)
        except Exception:
            pass

    def _read_process_details(self, pid, *, stage):
        try:
            return self._details(pid)
        except Exception as error:
            category = ("invalid_evidence" if isinstance(error, FixtureError) else
                        "os_error" if isinstance(error, OSError) else "unexpected_error")
            self._record_process_failure(stage, category, error)
            raise

    @staticmethod
    def _command_summary(command):
        # Bound diagnostic preparation independently of malformed direct callers.
        try:
            if not isinstance(command, (tuple, list)):
                return None, None
            count = len(command)
            if count > 128 or any(not isinstance(part, str) for part in command):
                return count, None
            if sum(len(os.fsencode(part)) + 1 for part in command) > 16384:
                return count, None
            raw = json.dumps(command, ensure_ascii=True, separators=(",", ":")).encode()
            return count, hashlib.sha256(raw).hexdigest()
        except Exception:
            return None, None

    def _require_process_details(self, actual, command, *, cwd=None, stage="live_capture"):
        expected_cwd = self.config.repository if cwd is None else cwd
        try:
            # Keep the original exact, short-circuit admission expression.
            qualified = (actual["command"] == tuple(command) and
                         Path(actual["executable"]).resolve() == Path(command[0]).resolve() and
                         Path(actual["cwd"]).resolve() == expected_cwd.resolve())
        except Exception as error:
            category = "os_error" if isinstance(error, OSError) else "unexpected_error"
            self._record_process_failure(stage, category, error)
            raise
        if not qualified:
            def equal(check):
                try:
                    return bool(check())
                except Exception:
                    return None
            try:
                actual_count, actual_hash = self._command_summary(actual.get("command"))
                expected_count, expected_hash = self._command_summary(command)
                self._record_process_failure(stage, "bound_mismatch",
                    argv_equal=equal(lambda: actual["command"] == tuple(command)),
                    exe_equal=equal(lambda: Path(actual["executable"]).resolve() == Path(command[0]).resolve()),
                    cwd_equal=equal(lambda: Path(actual["cwd"]).resolve() == expected_cwd.resolve()),
                    actual_argc=actual_count, expected_argc=expected_count,
                    actual_argv_sha256=actual_hash, expected_argv_sha256=expected_hash)
            except Exception:
                pass
        require(qualified, "process differs from bound executable/argv/source directory")

    def _record_binding(self, path, expected=None, maximum=512 * 1024 * 1024):
        # Full hashes are setup/phase-boundary work, never readiness-loop work.
        before = file_identity(path)
        digest = file_digest(path, maximum)
        require(file_identity(path) == before and (expected is None or digest == expected),
                "pinned file changed or hash differs")
        self._bindings[str(path)] = dict(path=path, sha256=digest, maximum=maximum, identity=before)
        self.manifest.setdefault("file_identities", {})[str(path)] = dict(
            sha256=digest, **before.__dict__)
        return digest

    def _attest_files(self, *, full=False):
        try:
            for value in self._bindings.values():
                require(file_identity(value["path"]) == value["identity"],
                        "pinned source/artifact/runtime metadata changed")
                if full:
                    require(file_digest(value["path"], value["maximum"]) == value["sha256"] and
                            file_identity(value["path"]) == value["identity"],
                            "pinned source/artifact/runtime hash changed")
        except Exception:
            self.attestation_failed = True
            raise FixtureError("fixture file attestation changed") from None

    def _require_live_identity(self, identity):
        current = self._inspect(identity.pid)
        require((current.pid, current.birth, current.parent, current.group, current.session) ==
                (identity.pid, identity.birth, identity.parent, identity.group, identity.session)
                and current.state != "Z", "process birth/session changed or exited")

    def _attest_live(self, identity, command, *, cwd=None):
        try:
            self._require_live_identity(identity)
            self._require_process_details(
                self._read_process_details(identity.pid, stage="live_capture"), command, cwd=cwd)
        except Exception:
            self.attestation_failed = True
            raise FixtureError("fixture live process attestation changed") from None

    def _bind(self):
        c = self.config
        require(re.fullmatch(r"[0-9a-f]{40}", c.source_commit) is not None,
                "invalid expected source commit")
        expected_ports = set(ROLES) | {r + "-health" for r in ROLES} | {"gateway-ws"}
        if c.input_mux_enabled:
            expected_ports.add("lobby-input-mux")
        require(set(c.ports) == expected_ports, "fixture needs exact six-role ports")
        require(all(type(p) is int and 0 < p <= 65535 for p in c.ports.values()) and
                len(set(c.ports.values())) == len(expected_ports),
                "invalid or overlapping fixture ports")
        require(0 < c.startup_timeout <= 120 and 0 < c.stop_timeout <= 30 and
                1 <= c.max_run_seconds <= self.max_run_limit_seconds, "invalid fixture deadlines")
        require(0 < len(c.source_pins) <= 256 and len(c.artifact_pins) == 5,
                "fixture source/artifact pins are missing or excessive")
        expected = {"auth": c.build / "services/auth/ArenaAuth",
                    "lobby": c.build / "services/lobby/ArenaLobby",
                    "gateway": c.build / "services/gateway/app/ArenaServer",
                    "room": c.build / "services/room/worker/ArenaRoom",
                    "descriptor": c.build / "shared/generated/rpc.desc"}
        require(set(c.artifact_pins) == set(expected), "wrong pinned artifact roles")
        self.manifest["pg_tools"] = {name: dict(path=str(c.pg_bin / name),
            sha256=self._record_binding(c.pg_bin / name)) for name in ("initdb", "postgres", "psql")}
        for role, path in expected.items():
            self._record_binding(path, c.artifact_pins[role])
            if role != "descriptor":
                require(os.access(path, os.X_OK) and bounded_bytes_header(path) == b"\x7fELF",
                        "fixture requires actual executable ELF services")
        for name, digest in c.source_pins.items():
            path = c.repository / name
            require(not Path(name).is_absolute() and ".." not in Path(name).parts and
                    path.resolve().is_relative_to(c.repository.resolve()), "unsafe source pin path")
            self._record_binding(path, digest, 4 * 1024 * 1024)
        self._record_binding(c.python)
        commit = self._tool("git-head", ("git", "rev-parse", "HEAD"), self.environment(), 5)
        require(commit.decode().strip() == c.source_commit, "source commit changed")
        dirty = self._tool("git-status", ("git", "status", "--porcelain", "--untracked-files=normal"),
                           self.environment(), 5)
        require(not dirty.strip(), "fixture requires a clean committed source checkout")

    def prepare(self):
        require(not self.prepared and not self.closed and self.started_at is None,
                "fixture preparation is once only")
        require(os.name == "posix" and os.geteuid() != 0, "private PG needs unprivileged Linux")
        require(len(os.fsencode(self.config.root / "socket")) + len("/.s.PGSQL.5432") < 108,
                "private PostgreSQL socket path exceeds Linux bound")
        self.config.root.mkdir(mode=0o700)
        self.root_owned = True
        require(self.config.root.stat().st_uid == os.geteuid() and stat.S_IMODE(self.config.root.stat().st_mode) == 0o700,
                "fixture root must be private")
        for name in ("logs", "socket", "state", "config"):
            (self.config.root / name).mkdir(mode=0o700)
        self.started_at = self._now()
        self._observation_environment(prepare=True)
        self._write_runtime()
        self._bind()
        self._validate_launcher()
        c = self.config
        command = [c.pg_bin / "initdb", "-D", c.root / "data", "-U", "arena_test",
                   "--no-locale", "--encoding=UTF8", "--auth-local=trust", "--auth-host=reject"]
        if c.pg_share is not None:
            command.extend(("-L", c.pg_share))
        self._tool("initdb", command, self.environment("postgres"), 40)
        command = [c.pg_bin / "postgres", "-D", c.root / "data", "-c", "listen_addresses=",
            "-c", "unix_socket_directories=" + str(c.root / "socket"),
            "-c", "unix_socket_permissions=0700", "-c", "port=5432", "-c", "max_connections=32",
            "-c", "shared_buffers=16MB", "-c", "max_wal_size=64MB", "-c", "min_wal_size=32MB",
            "-c", "log_min_messages=warning", "-c", "logging_collector=off", "-c", "timezone=UTC"]
        self.postgres = self._spawn("postgres", command, self.environment("postgres"))
        def database_ready():
            try:
                with self._connection("postgres") as connection:
                    connection.execute("SELECT 1")
                return True
            except Exception:
                return False
        self._until(database_ready, 15, "private PostgreSQL readiness")
        self._attest_live(self.postgres["identity"], self.postgres["details"]["command"],
                          cwd=c.root / "data")
        self.manifest["postgres_ready_cwd"] = str(c.root / "data")
        with self._connection("postgres") as connection:
            connection.execute("CREATE DATABASE arena_day35_fixture")
        self._tool("migration", (c.python, c.repository / "services/storage/migrate.py", "up"),
                   self.environment(), 95)
        with self._connection() as connection:
            self.seed = seed_players(connection, self.nonce, self.password)
        self.manifest.update(account_count=2002, seed_identity_sha256=hashlib.sha256(json.dumps(
            [row.__dict__ for row in self.seed.accounts], sort_keys=True).encode()).hexdigest())
        self.prepared = True
        self._save_manifest()
        return self.seed

    def _write_runtime(self):
        nodes = [dict(service="room" if role.startswith("room-") else role,
                      nodeId=role, host="127.0.0.1", port=self.config.ports[role], ready=True)
                 for role in ROLES]
        runtime = dict(version="1", desiredReady=True, drainGraceMs=5000, nodes=nodes)
        path = self.config.root / "config/runtime.json"
        with private_file(path) as stream:
            json.dump(runtime, stream, separators=(",", ":"))
        self.manifest.update(runtime_sha256=self._record_binding(path, maximum=MAX_LOG),
                             ports=dict(self.config.ports))

    def launcher_command(self):
        c = self.config
        command = [c.python, c.repository / "tools/runtime/RunServices.py", "--repo-root", c.repository,
            "--build-dir", c.build, "--python", c.python,
            "--storage-workers", str(c.storage_workers), "--state-dir", c.root / "state",
            "--log-dir", self.logs, "--descriptor", c.build / "shared/generated/rpc.desc",
            "--startup-timeout", str(c.startup_timeout), "--stop-timeout", str(c.stop_timeout),
            "--probe-timeout", ".25", "--kill-timeout", "2", "--restart-attempts", "0",
            "--room-bin", c.build / "services/room/worker/ArenaRoom"]
        for role in SERVICES:
            command.extend(("--" + role + "-port", str(c.ports[role]),
                            "--" + role + "-health-port", str(c.ports[role + "-health"]),
                            "--" + role + "-runtime-config", c.root / "config/runtime.json"))
        for role in ("room-a", "room-b"):
            command.extend(("--room-node", role + ":" + str(c.ports[role]),
                            "--room-health-port", role + ":" + str(c.ports[role + "-health"])))
        command.extend(("--room-runtime-config", c.root / "config/runtime.json",
                        "--gateway-ws-port", str(c.ports["gateway-ws"])))
        return tuple(map(str, command))

    def _observation_environment(self, *, prepare=False):
        """Prepare only an owned output subtree; never forward to PG/tools."""
        values = self.config.observation_environment
        capture_name, port_name, directory_name, nonce_name, source_name = OBSERVATION_ENV

        def number(name, maximum):
            value = values.get(name, "0" if name == capture_name else None)
            require(isinstance(value, str) and value.isascii() and value.isdecimal() and
                    len(value) <= 10 and int(value) <= maximum, "invalid " + name)
            return int(value)

        if not number(capture_name, 1):
            return {capture_name: values[capture_name]} if capture_name in values else {}
        port = number(port_name, 65535)
        require(port > 0 and port not in self.config.ports.values(),
                "private observation port must not overlap fixture listeners")
        for name, length in ((nonce_name, 32), (source_name, 64)):
            value = values.get(name)
            require(isinstance(value, str) and len(value) == length and
                    all(c in "0123456789abcdef" for c in value) and bool(value.strip("0")),
                    "invalid " + name)
        raw = values.get(directory_name)
        try:
            require(isinstance(raw, str) and raw and len(os.fsencode(raw)) <= 4096 and
                    not raw.endswith("/") and not any(ord(c) < 32 or ord(c) == 127 for c in raw),
                    "invalid " + directory_name)
            root = self.config.root
            path = Path(raw)
            require(self.root_owned and root.resolve(strict=True) == root and
                    path.is_absolute() and str(path.resolve()) == raw and path != root and
                    path.is_relative_to(root), "observation output must be fixture-owned")
            relative = path.relative_to(root)
            require(relative.parts[0] not in {"logs", "socket", "state", "config", "data"},
                    "observation output must not replace fixture resources")
            current = root
            for part in ("", *relative.parts):
                current = current / part
                if prepare and part:
                    current.mkdir(mode=0o700, exist_ok=True)
                info = current.lstat()
                require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and
                        stat.S_IMODE(info.st_mode) == 0o700 and current.resolve(strict=True) == current,
                        "observation output must be private and owned")
        except (OSError, RuntimeError, ValueError, UnicodeError):
            raise FixtureError("invalid " + directory_name) from None
        return dict(values)

    def _launcher_environment(self):
        environment = self.environment()
        environment.pop("LD_LIBRARY_PATH", None)
        environment.update(self.tokens)
        environment.update(self.config.capacity_environment)
        environment.update(self.config.input_mux_environment())
        environment.update(self._observation_environment())
        return environment

    def _validate_launcher(self):
        # Use the real source-pinned pure configuration parser before PG starts.
        name = "day35_fixture_launcher_" + self.nonce
        source = self.config.repository / "tools/runtime/RunServices.py"
        require(str(source) in self._bindings, "production launcher source must be hash-pinned")
        binding = self._bindings[str(source)]
        raw = bounded_bytes(source, 4 * 1024 * 1024)
        require(file_identity(source) == binding["identity"] and
                hashlib.sha256(raw).hexdigest() == binding["sha256"],
                "production launcher source changed before preflight")
        # Compile exactly the pinned bytes. SourceFileLoader could consume a
        # stale ignored .pyc or create __pycache__ in the committed checkout.
        module = ModuleType(name)
        module.__file__ = str(source)
        sys.modules[name] = module
        try:
            exec(compile(raw, str(source), "exec"), module.__dict__)
            allowed = set().union(*(set(values) for values in module.NUMERIC_ENV.values()))
            allowed.add("ARENA_ROOM_WORKER_PROFILES")
            require(set(self.config.capacity_environment) <= allowed,
                    "fixture capacity settings cannot replace credentials or endpoints")
            self.launcher_plan = module.configuration(
                module.arguments(self.launcher_command()[2:]), self._launcher_environment())
            require(tuple(child.role for child in self.launcher_plan.specs) == ROLES,
                    "launcher plan must own exactly six roles")
            mux = self.config.input_mux_environment()
            mux_names = ("ARENA_LOBBY_INPUT_MUX_PORT", "ARENA_LOBBY_INPUT_MUX_WINDOW",
                         "ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW")
            for child in self.launcher_plan.specs:
                actual = {name: child.environment[name] for name in mux_names
                          if name in child.environment}
                require(actual == (mux if child.role in ("gateway", "lobby") else {}),
                        "launcher input mux settings differ from exact role binding")
        except FixtureError:
            raise
        except Exception:
            raise FixtureError("production launcher configuration rejected fixture") from None
        finally:
            sys.modules.pop(name, None)
        self.manifest["role_config_sha256"] = {child.role: hashlib.sha256(json.dumps(
            dict(command=child.command, environment=child.environment), sort_keys=True).encode()).hexdigest()
            for child in self.launcher_plan.specs}

    def start(self):
        require(self.prepared and not self.started and not self.closed and self.launcher is None,
                "fixture is not startable")
        self._attest_files(full=True)
        environment = self._launcher_environment()
        self.manifest["launcher_environment_sha256"] = hashlib.sha256(
            json.dumps(environment, sort_keys=True).encode()).hexdigest()
        self.launcher = self._spawn("launcher", self.launcher_command(), environment)
        self._until(lambda: self._capture_roles(), 6 * self.config.startup_timeout + 5,
                    "production six-role readiness")
        self.started = True
        self._save_manifest()
        return self.snapshot()

    def _rows(self):
        if self.launcher is None:
            return []
        rows = []
        for line in bounded_bytes(self.launcher["log"]).decode(errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows

    def _capture_roles(self):
        rows = self._rows()
        require(not any(fault_event(row) for row in rows),
                "production launcher reported lifecycle failure")
        starts = [row for row in rows if row.get("event") == "started"]
        require(len(starts) <= 6 and all(row.get("attempt") == 0 for row in starts),
                "no-fault fixture observed a service restart")
        for row in starts:
            role = row.get("role")
            require(role in ROLES and type(row.get("pid")) is int, "unexpected service start record")
            if role not in self.roles:
                identity = self._inspect(row["pid"])
                require(identity.parent == self.launcher["process"].pid and
                        identity.group == identity.pid and identity.session == identity.pid and
                        identity.state != "Z", "service is not a live child owned by launcher")
                require(self.launcher_plan is not None, "missing bound launcher role plan")
                expected = next(child for child in self.launcher_plan.specs if child.role == role)
                actual = self._read_process_details(identity.pid, stage="live_capture")
                self._require_process_details(actual, expected.command)
                self.manifest.setdefault("role_runtime", {})[role] = dict(
                    executable=actual["executable"], command=list(actual["command"]), cwd=actual["cwd"])
                self.roles[role] = identity
            require(self.roles[role].pid == row["pid"], "duplicate service lifetime")
        require([row["role"] for row in starts] == list(ROLES[:len(starts)]),
                "unexpected production service start order")
        return len(self.roles) == 6 and any(row.get("event") == "stack_ready" for row in rows)

    def _check(self):
        self._attest_files()
        require(self.started_at is not None and self._now() - self.started_at <= self.config.max_run_seconds,
                "fixture lifetime exceeded original deadline")
        files = list(self.logs.iterdir())
        require(len(files) <= MAX_LOG_FILES, "fixture log bounds exceeded")
        sizes = []
        for path in files:
            info = path.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_size <= self.config.log_file_limit_bytes,
                    "fixture log bounds exceeded")
            sizes.append(info.st_size)
        require(sum(sizes) <= self.config.log_total_limit_bytes, "fixture total log bound exceeded")
        for owned in (self.postgres, self.launcher):
            if owned is not None:
                require(owned["process"].poll() is None, "fixture owner exited unexpectedly")

    def _until(self, predicate, timeout, label):
        deadline = self._now() + timeout
        while self._now() < deadline:
            self._check()
            if predicate():
                return
            self._sleep(.01)
        raise FixtureError("deadline waiting for " + label)

    def snapshot(self):
        require(self.started and not self.closed, "fixture is not running")
        self._check()
        require(self._capture_roles(), "production stack readiness evidence disappeared")
        for role, expected in self.roles.items():
            command = next(child.command for child in self.launcher_plan.specs if child.role == role)
            self._attest_live(expected, command)
        for owned in (self.launcher, self.postgres):
            cwd = self.config.root / "data" if owned is self.postgres else self.config.repository
            self._attest_live(owned["identity"], owned["details"]["command"], cwd=cwd)
        self.manifest["last_live_attestation_monotonic"] = self._now()
        return dict(nonce=self.nonce, roles={role: value.__dict__.copy() for role, value in self.roles.items()},
                    postgres=self.postgres["identity"].__dict__.copy(),
                    launcher=self.launcher["identity"].__dict__.copy(), scope="fixture ownership only")

    def _save_manifest(self):
        require(self.root_owned, "binding output directory is not fixture-owned")
        self.manifest["roles"] = {role: value.__dict__ for role, value in self.roles.items()}
        self.manifest_serial += 1
        path = self.config.root / ("binding-" + str(self.manifest_serial) + ".json")
        with private_file(path) as stream:
            json.dump(self.manifest, stream, sort_keys=True, indent=2)

    def stop(self):
        if self.launcher is not None:
            self._signal(self.launcher, signal.SIGTERM)
            code = self.launcher["process"].wait(timeout=6 * (self.config.stop_timeout + 2) + 10)
            require(code == 0, "production launcher did not stop cleanly")
            rows = self._rows()
            require(not any(fault_event(row) for row in rows),
                    "normal fixture shutdown needed forced cleanup or observed a fault")
            require({row.get("role") for row in rows if row.get("event") == "stopped"} == set(ROLES),
                    "launcher did not report all six service joins")
            for expected in self.roles.values():
                try:
                    actual = self._inspect(expected.pid)
                except FileNotFoundError:
                    continue
                require(actual.birth != expected.birth, "launcher retained an owned service birth")

    def close(self):
        if self.closed:
            return
        errors = []
        try:
            self.stop()
        except Exception:
            errors.append("launcher cleanup incomplete")
        # Resolve every non-PG owner first, including a launcher/tool whose
        # post-Popen inspection failed. Never stop PG underneath a live owner.
        for owned in self.owned:
            if owned is self.postgres:
                continue
            if owned["process"].poll() is None:
                errors.append("non-PostgreSQL owner remains live")
                continue
            owned["process"].wait(timeout=0)
            try:
                require(owned["identity"] is not None,
                        "owner exit lacks original group/session evidence")
                require(not self._groups(owned["identity"]),
                        "owner group/session still contains descendants")
            except Exception:
                errors.append("non-PostgreSQL group closure is unproven")
        # Keep private PG alive while any owner identity or join is uncertain.
        # No directory is deleted and no unverified process is signaled.
        if not errors and self.postgres is not None:
            try:
                self._signal(self.postgres, signal.SIGTERM)
                require(self.postgres["process"].wait(timeout=20) == 0,
                        "foreground PostgreSQL did not stop cleanly")
                require(self.postgres["identity"] is not None and
                        not self._groups(self.postgres["identity"]),
                        "foreground PostgreSQL group/session did not close")
            except Exception:
                errors.append("PostgreSQL cleanup incomplete")
        self.closed = not errors
        if self.closed and self.started:
            try:
                self._attest_files(full=True)
            except FixtureError:
                pass  # Physical cleanup is complete; normal-run attestation still fails.
        self.manifest.update(closed=self.closed, cleanup_errors=errors,
                             attestation_failed=self.attestation_failed)
        if self.root_owned:
            self._save_manifest()
        require(not errors, "fixture cleanup incomplete; retain private evidence and owned identities")
        require(not self.attestation_failed, "fixture attestation failed despite completed cleanup")

    def __enter__(self):
        try:
            self.prepare()
            self.start()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *_):
        self.close()


def bounded_bytes_header(path):
    with path.open("rb") as stream:
        return stream.read(4)

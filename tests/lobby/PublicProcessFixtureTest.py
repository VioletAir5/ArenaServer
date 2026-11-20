#!/usr/bin/env python3
"""Pure ownership/configuration contracts: no PostgreSQL or service is launched."""
import contextlib
import json
import importlib.machinery
import os
from pathlib import Path
import signal
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

import PublicProcessFixture as fixture


class FakeProcess:
    def __init__(self, pid, events=None):
        self.pid = pid
        self.returncode = None
        self.events = [] if events is None else events

    def poll(self):
        return self.returncode

    def send_signal(self, number):
        self.events.append(("signal", self.pid, number))
        self.returncode = 0

    def wait(self, timeout=None):
        self.events.append(("wait", self.pid))
        self.returncode = 0 if self.returncode is None else self.returncode
        return self.returncode


class FakeConnection:
    def __init__(self):
        self.statements = []
        self.batches = []
        self.transactions = 0
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    @contextlib.contextmanager
    def transaction(self):
        self.transactions += 1
        yield

    def cursor(self):
        return contextlib.nullcontext(self)

    def executemany(self, sql, values):
        self.batches.append((sql, list(values)))

    def execute(self, sql, values=None):
        self.statements.append((sql, values))
        return self

    def fetchone(self):
        return (2002, 2002)


def config(root, **changes):
    roles = ("storage", "auth", "room-a", "room-b", "lobby", "gateway")
    names = (*roles, *(r + "-health" for r in roles), "gateway-ws")
    values = dict(repository=root / "repo", build=root / "build", python=Path("/usr/bin/python3"),
                  pg_bin=root / "pg", root=root / "run", source_commit="a" * 40,
                  source_pins={"tools/runtime/RunServices.py": "b" * 64},
                  artifact_pins={r: "c" * 64 for r in ("auth", "lobby", "gateway", "room", "descriptor")},
                  ports={name: 20000 + index for index, name in enumerate(names)})
    values.update(changes)
    return fixture.FixtureConfig(**values)


class PublicProcessFixtureTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def make(self, **options):
        c = options.pop("config", config(self.root))
        return fixture.PublicProcessFixture(c, popen=options.pop("popen", Mock()),
                                            groups=options.pop("groups", Mock(return_value=())), **options)

    def directories(self, instance):
        instance.config.root.mkdir(mode=0o700)
        instance.root_owned = True
        instance.logs.mkdir(mode=0o700)

    def running(self):
        instance = self.make()
        self.directories(instance)
        instance.started = True
        instance.started_at = instance._now()
        roles = ("storage", "auth", "room-a", "room-b", "lobby", "gateway")
        identities = {1000 + index: fixture.ProcessIdentity(
            1000 + index, 2000 + index, 900, 1000 + index, 1000 + index, "S")
            for index in range(6)}
        identities.update({900: fixture.ProcessIdentity(900, 100, os.getpid(), 900, 900, "S"),
                           800: fixture.ProcessIdentity(800, 101, os.getpid(), 800, 800, "S")})
        names = {**{1000 + index: role for index, role in enumerate(roles)},
                 900: "launcher", 800: "postgres"}
        details = {pid: dict(executable="/usr/bin/python3", command=("/usr/bin/python3", role),
                            cwd=str(instance.config.repository)) for pid, role in names.items()}
        details[800]["cwd"] = str(instance.config.root / "data")
        instance.roles = {role: identities[1000 + index] for index, role in enumerate(roles)}
        instance.launcher_plan = types.SimpleNamespace(specs=tuple(types.SimpleNamespace(
            role=role, command=("/usr/bin/python3", role)) for role in roles))
        instance.launcher = dict(role="launcher", process=FakeProcess(900), identity=identities[900],
                                 details=dict(details[900]))
        instance.postgres = dict(role="postgres", process=FakeProcess(800), identity=identities[800],
                                 details=dict(details[800]))
        instance.owned = [instance.launcher, instance.postgres]
        instance._capture_roles = Mock(return_value=True)
        instance._rows = Mock(return_value=[dict(event="stopped", role=role) for role in roles])
        def inspect(pid):
            if pid >= 1000 and instance.launcher["process"].poll() is not None:
                raise FileNotFoundError()
            return identities[pid]
        instance._inspect = inspect
        instance._details = lambda pid: details[pid]
        return instance, identities, details

    def test_config_copies_input_bindings_and_preserves_exact_role_ports(self):
        ports = dict(config(self.root).ports)
        original = dict(ports)
        c = config(self.root, ports=ports)
        ports["gateway"] = 1
        self.assertEqual(dict(c.ports), original)
        with self.assertRaises(TypeError):
            c.ports["gateway"] = 1
        self.assertEqual(len(c.ports), 13)

    def test_storage_worker_bound_is_typed_finite_and_default_compatible(self):
        self.assertEqual(config(self.root).storage_workers, 4)
        for value in (False, True, 0, 17, -1, "5", 5.0, None):
            with self.subTest(value=value), self.assertRaisesRegex(
                    fixture.FixtureError, "Storage worker bound"):
                config(self.root, storage_workers=value)
        self.assertFalse((self.root / "run").exists())

    def test_storage_worker_capacity_is_explicit_in_launcher_and_manifest(self):
        for workers in (1, 4, 5, 16):
            with self.subTest(workers=workers):
                instance = self.make(config=config(self.root, storage_workers=workers))
                command = instance.launcher_command()
                self.assertEqual(command.count("--storage-workers"), 1)
                self.assertEqual(command[command.index("--storage-workers") + 1], str(workers))
                self.assertEqual(instance.manifest["storage_workers"], workers)
                self.assertNotIn("--publish", command)
                instance._popen.assert_not_called()
                self.assertFalse(instance.root_owned)

    def mux_config(self, **changes):
        ports = dict(config(self.root).ports, **{"lobby-input-mux": 45000})
        values = dict(input_mux_enabled=True, ports=ports)
        values.update(changes)
        return config(self.root, **values)

    def mux_launcher(self, instance, owners=("lobby", "gateway")):
        source = instance.config.repository / "tools/runtime/RunServices.py"
        source.parent.mkdir(parents=True)
        source.write_text(
            'from types import SimpleNamespace\n'
            'NUMERIC_ENV = {"gateway": {"ARENA_LOBBY_INPUT_MUX_WINDOW": 1024,\n'
            '    "ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW": 1023},\n'
            '    "lobby": {"ARENA_LOBBY_INPUT_MUX_WINDOW": 1024}}\n'
            'def arguments(argv): return argv\n'
            'def configuration(args, environment):\n'
            '    roles = ("storage", "auth", "room-a", "room-b", "lobby", "gateway")\n'
            '    owners = ' + repr(owners) + '\n'
            '    names = ("ARENA_LOBBY_INPUT_MUX_PORT", "ARENA_LOBBY_INPUT_MUX_WINDOW",\n'
            '             "ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW")\n'
            '    return SimpleNamespace(specs=tuple(SimpleNamespace(role=role,\n'
            '        command=("bound", role), environment={name: environment[name]\n'
            '        for name in names if role in owners and name in environment}) for role in roles))\n')
        instance._record_binding(source)

    def test_input_mux_default_preserves_thirteen_ports_environment_and_argv(self):
        instance = self.make()
        self.assertIs(instance.config.input_mux_enabled, False)
        self.assertEqual(len(instance.config.ports), 13)
        self.assertEqual(instance.config.input_mux_environment(), {})
        self.assertNotIn("lobby_input_mux", instance.manifest)
        for name in ("ARENA_LOBBY_INPUT_MUX_PORT", "ARENA_LOBBY_INPUT_MUX_WINDOW"):
            self.assertNotIn(name, instance._launcher_environment())
            self.assertNotIn(name, instance.environment())
            self.assertNotIn(name, instance.launcher_command())
        self.assertEqual(instance.launcher_command().count("--room-node"), 2)
        self.assertFalse(instance.config.root.exists())
        instance._popen.assert_not_called()

    def test_input_mux_opt_in_owns_unique_port_default_window_and_frozen_mapping(self):
        ports = dict(config(self.root).ports, **{"lobby-input-mux": 45000})
        c = self.mux_config(ports=ports)
        ports["lobby-input-mux"] = 45001
        instance = self.make(config=c)
        expected = {"ARENA_LOBBY_INPUT_MUX_PORT": "45000",
                    "ARENA_LOBBY_INPUT_MUX_WINDOW": "16"}
        self.assertEqual(c.input_mux_environment(), expected)
        self.assertEqual(len(c.ports), 14)
        self.assertEqual(instance.manifest["lobby_input_mux"], {"port": 45000, "window": 16})
        environment = instance._launcher_environment()
        self.assertEqual({name: environment[name] for name in expected}, expected)
        self.assertTrue(set(expected).isdisjoint(instance.environment()))
        self.assertEqual(instance.launcher_command(),
                         self.make().launcher_command())
        with self.assertRaises(TypeError):
            c.ports["lobby-input-mux"] = 45001
        instance._popen.assert_not_called()
        self.assertFalse(c.root.exists())

    def test_input_mux_window_accepts_exact_finite_boundaries_and_canonicalizes_decimal(self):
        for window in ("1", "16", "256", "0768", "1024"):
            with self.subTest(window=window):
                instance = self.make(config=self.mux_config(
                    capacity_environment={"ARENA_LOBBY_INPUT_MUX_WINDOW": window}))
                self.assertEqual(instance._launcher_environment()["ARENA_LOBBY_INPUT_MUX_WINDOW"],
                                 str(int(window)))
                self.assertEqual(instance.manifest["lobby_input_mux"]["window"], int(window))
                instance._popen.assert_not_called()
        self.assertFalse((self.root / "run").exists())

    def test_input_mux_rejects_disabled_settings_endpoint_override_and_invalid_window(self):
        for changes in (
                {"input_mux_enabled": 1}, {"input_mux_enabled": "true"},
                {"ports": dict(config(self.root).ports, **{"lobby-input-mux": 45000})},
                {"capacity_environment": {"ARENA_LOBBY_INPUT_MUX_WINDOW": "16"}},
                {"capacity_environment": {"ARENA_LOBBY_INPUT_MUX_PORT": "45000"}}):
            with self.subTest(changes=changes), self.assertRaises(fixture.FixtureError):
                config(self.root, **changes)
        for value in ("0", "1025", "-1", "+16", " 16", "１６", "", None, 16, "0" * 11,
                      "private-invalid-window"):
            with self.subTest(value=value), self.assertRaises(fixture.FixtureError) as raised:
                self.mux_config(capacity_environment={"ARENA_LOBBY_INPUT_MUX_WINDOW": value})
            self.assertNotIn("private-invalid-window", str(raised.exception))
        with self.assertRaisesRegex(fixture.FixtureError, "owned ports"):
            self.mux_config(capacity_environment={"ARENA_LOBBY_INPUT_MUX_PORT": "45000"})
        self.assertFalse((self.root / "run").exists())

    def test_input_mux_rejects_missing_extra_duplicate_and_noninteger_private_ports(self):
        original = dict(config(self.root).ports)
        for value in (*original.values(), 0, 65536, True, False, "45000", 45000.0, None):
            with self.subTest(value=value), self.assertRaises(fixture.FixtureError):
                self.mux_config(ports=dict(original, **{"lobby-input-mux": value}))
        for ports in (original,
                      dict(original, **{"lobby-input-mux": 45000, "foreign-extra": 45001}),
                      {name: value for name, value in self.mux_config().ports.items()
                       if name != "room-a"}):
            with self.subTest(ports=ports), self.assertRaises(fixture.FixtureError):
                self.mux_config(ports=ports)
        self.assertFalse((self.root / "run").exists())

    def test_input_mux_pinned_preflight_requires_literal_gateway_and_lobby_roles_only(self):
        instance = self.make(config=self.mux_config())
        self.mux_launcher(instance)
        instance._validate_launcher()
        expected_by_role = {
            "storage": {}, "auth": {}, "room-a": {}, "room-b": {},
            "lobby": {"ARENA_LOBBY_INPUT_MUX_PORT": "45000",
                      "ARENA_LOBBY_INPUT_MUX_WINDOW": "16"},
            "gateway": {"ARENA_LOBBY_INPUT_MUX_PORT": "45000",
                        "ARENA_LOBBY_INPUT_MUX_WINDOW": "16"}}
        self.assertEqual({child.role: child.environment
                          for child in instance.launcher_plan.specs}, expected_by_role)
        instance._popen.assert_not_called()

    def test_input_mux_result_window_is_bound_to_the_two_private_peers(self):
        result_name = "ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW"
        instance = self.make(config=self.mux_config(
            capacity_environment={"ARENA_LOBBY_INPUT_MUX_WINDOW": "768", result_name: "064"}))
        self.mux_launcher(instance)
        instance._validate_launcher()
        self.assertEqual(instance.manifest["lobby_input_mux"]["result_window"], 64)
        self.assertEqual({child.role: child.environment[result_name]
                          for child in instance.launcher_plan.specs
                          if result_name in child.environment},
                         {"lobby": "64", "gateway": "64"})

    def test_input_mux_preflight_rejects_missing_or_unrelated_role_forwarding(self):
        for owners in (("gateway",), ("lobby",),
                       ("gateway", "lobby", "room-a"),
                       ("gateway", "lobby", "auth"),
                       ("gateway", "lobby", "storage")):
            with self.subTest(owners=owners), tempfile.TemporaryDirectory() as temporary:
                other = Path(temporary)
                ports = dict(config(other).ports, **{"lobby-input-mux": 45000})
                instance = self.make(config=config(other, input_mux_enabled=True, ports=ports))
                self.mux_launcher(instance, owners)
                with self.assertRaisesRegex(fixture.FixtureError, "exact role binding"):
                    instance._validate_launcher()
                instance._popen.assert_not_called()
                self.assertFalse(instance.config.root.exists())

    def test_input_mux_port_cannot_overlap_private_observation_listener(self):
        values = self.observation(ARENA_NORMAL_ACK_OPERATIONS_PORT="45000")
        instance = self.make(config=self.mux_config(observation_environment=values))
        with self.assertRaisesRegex(fixture.FixtureError, "overlap fixture listeners"):
            instance._observation_environment(prepare=True)
        instance._popen.assert_not_called()
        self.assertFalse(instance.config.root.exists())

    def test_seed_has_2002_unique_parameterized_account_player_pairs(self):
        connection = FakeConnection()
        credentials = fixture.seed_players(connection, "f" * 32, "private-fixture-password")
        self.assertEqual(connection.transactions, 1)
        self.assertEqual(len(connection.batches), 2)
        account_sql, accounts = connection.batches[0]
        player_sql, players = connection.batches[1]
        self.assertEqual(len(accounts), 2002)
        self.assertEqual(len(players), 2002)
        self.assertEqual(len({row[0] for row in accounts}), 2002)
        self.assertEqual(len({row[1] for row in accounts}), 2002)
        self.assertEqual([row[0] for row in accounts], list(range(1, 2003)))
        self.assertEqual([(row[0], row[1]) for row in players], [(i, i) for i in range(1, 2003)])
        self.assertTrue(all(row[3] == 1500 for row in players))
        self.assertIn("VALUES (%s,%s,%s)", account_sql)
        self.assertIn("VALUES (%s,%s,%s,%s)", player_sql)
        self.assertNotIn("private-fixture-password", account_sql + player_sql + repr(credentials))
        self.assertRegex(accounts[0][2], r"^\$arena-pbkdf2-sha256\$100000\$[0-9a-f]{32}\$[0-9a-f]{64}$")
        self.assertEqual(len(credentials.accounts), 2002)

    def test_spawn_records_foreground_birth_session_and_private_log(self):
        process = FakeProcess(500)
        popen = Mock(return_value=process)
        identity = fixture.ProcessIdentity(500, 123, os.getpid(), 500, 500, "S")
        instance = self.make(popen=popen, inspect=Mock(return_value=identity),
            details=Mock(return_value=dict(executable="/private/pg/postgres",
                command=("/private/pg/postgres", "-D", "/private/data"),
                cwd=str(self.root / "repo"))))
        self.directories(instance)
        owned = instance._spawn("postgres", ("/private/pg/postgres", "-D", "/private/data"), {})
        self.assertEqual(owned["identity"], identity)
        self.assertEqual(popen.call_args.args[0][0], "/private/pg/postgres")
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        self.assertTrue(popen.call_args.kwargs["close_fds"])
        self.assertEqual((instance.logs / "postgres.log").stat().st_mode & 0o777, 0o600)
        self.assertEqual(instance.manifest["processes"][0]["birth"], 123)
        self.assertNotIn("process_attestation_failure", instance.manifest)

    def test_spawn_waits_for_transient_empty_argv_on_the_same_child(self):
        command = ("/bound/python3", "RunServices.py")
        process = FakeProcess(500)
        identity = fixture.ProcessIdentity(500, 123, os.getpid(), 500, 500, "S")
        actual = dict(command=command, executable=command[0], cwd=str(self.root / "repo"))
        snapshots = Mock(side_effect=[dict(actual, command=()), actual])
        sleeper = Mock()
        instance = self.make(popen=Mock(return_value=process),
                             inspect=Mock(return_value=identity), details=snapshots, sleep=sleeper)
        self.directories(instance)

        owned = instance._spawn("launcher", command, {})

        self.assertEqual(owned["details"], actual)
        self.assertEqual(snapshots.call_count, 2)
        sleeper.assert_called_once()
        self.assertNotIn("process_attestation_failure", instance.manifest)

    def test_spawn_rejects_a_changed_birth_after_an_empty_snapshot(self):
        command = ("/bound/python3", "RunServices.py")
        process = FakeProcess(500)
        identity = fixture.ProcessIdentity(500, 123, os.getpid(), 500, 500, "S")
        replaced = fixture.ProcessIdentity(500, 124, os.getpid(), 500, 500, "S")
        snapshots = Mock(return_value=dict(command=(), executable=command[0],
                                           cwd=str(self.root / "repo")))
        instance = self.make(popen=Mock(return_value=process),
                             inspect=Mock(side_effect=[identity, replaced]),
                             details=snapshots, sleep=Mock())
        self.directories(instance)

        with self.assertRaisesRegex(fixture.FixtureError, "process birth/session changed or exited"):
            instance._spawn("launcher", command, {})

        snapshots.assert_called_once_with(500)
        self.assertEqual(instance.launcher["identity"], identity)
        self.assertNotIn("details", instance.launcher)

    def test_spawn_bad_command_evidence_stays_rejected_with_private_diagnostics(self):
        secret = "private-process-marker"
        command = ("/bound/python3", "RunServices.py")
        for kind in ("malformed", "empty", "command", "executable", "cwd"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temporary:
                c = config(Path(temporary))
                process = FakeProcess(500)
                identity = fixture.ProcessIdentity(500, 123, os.getpid(), 500, 500, "S")
                actual = dict(command=(command[0], secret) if kind == "command" else command,
                    executable="/private/" + secret if kind == "executable" else command[0],
                    cwd=str(c.root / secret) if kind == "cwd" else str(c.repository))
                def read_details(pid):
                    if kind not in ("malformed", "empty"):
                        return actual
                    raw = secret.encode() if kind == "malformed" else b""
                    with patch.object(fixture, "bounded_bytes", return_value=raw), \
                            patch.object(fixture.os, "readlink", side_effect=[command[0], str(c.repository)]):
                        return fixture.process_details(pid)
                details = Mock(side_effect=read_details)
                instance = self.make(config=c, popen=Mock(return_value=process),
                                     inspect=Mock(return_value=identity), details=details)
                self.directories(instance)
                message = "invalid process command evidence" if kind == "malformed" else \
                          "process differs from bound executable/argv/source directory"
                with self.assertRaisesRegex(fixture.FixtureError, message):
                    instance._spawn("launcher", command, {"PRIVATE_TEST_TOKEN": secret})
                self.assertEqual(details.call_args_list,
                                 [unittest.mock.call(500)] * (3 if kind == "empty" else 1))
                self.assertIs(instance.launcher, instance.owned[0])
                self.assertEqual(instance.launcher["identity"], identity)
                self.assertEqual(instance.manifest["processes"][0]["identity_status"], "verified")
                self.assertNotIn("details", instance.launcher)
                self.assertNotIn("owner_runtime", instance.manifest)
                failure = instance.manifest["process_attestation_failure"]
                if kind == "malformed":
                    self.assertEqual(failure, dict(stage="initial_spawn", category="invalid_evidence", errno=None))
                else:
                    self.assertEqual(set(failure), {"stage", "category", "errno", "argv_equal", "exe_equal",
                        "cwd_equal", "actual_argc", "expected_argc", "actual_argv_sha256", "expected_argv_sha256"})
                    self.assertEqual((failure["stage"], failure["category"], failure["errno"]),
                                     ("initial_spawn", "bound_mismatch", None))
                    self.assertEqual((failure["argv_equal"], failure["exe_equal"], failure["cwd_equal"]),
                                     (kind not in ("empty", "command"), kind != "executable", kind != "cwd"))
                    self.assertEqual((failure["actual_argc"], failure["expected_argc"]),
                                     (0 if kind == "empty" else 2, 2))
                    self.assertRegex(failure["actual_argv_sha256"], r"^[0-9a-f]{64}$")
                    self.assertRegex(failure["expected_argv_sha256"], r"^[0-9a-f]{64}$")
                    self.assertEqual(failure["actual_argv_sha256"] == failure["expected_argv_sha256"],
                                     kind not in ("empty", "command"))
                self.assertNotIn(secret, json.dumps(instance.manifest))
                self.assertNotIn("PRIVATE_TEST_TOKEN", json.dumps(instance.manifest))
                self.assertEqual(process.events, [])
                self.assertIsNone(process.poll())

    def test_detail_errors_keep_original_exception_and_registered_ownership(self):
        secret = "private-detail-error-marker"
        cases = ((fixture.FixtureError(secret), "invalid_evidence", None),
                 (PermissionError(13, secret), "os_error", 13),
                 (ValueError(secret), "unexpected_error", None))
        for error, category, number in cases:
            with self.subTest(category=category), tempfile.TemporaryDirectory() as temporary:
                process = FakeProcess(500)
                identity = fixture.ProcessIdentity(500, 123, os.getpid(), 500, 500, "S")
                details = Mock(side_effect=error)
                instance = self.make(config=config(Path(temporary)), popen=Mock(return_value=process),
                                     inspect=Mock(return_value=identity), details=details)
                self.directories(instance)
                with self.assertRaises(type(error)) as caught:
                    instance._spawn("launcher", ("/bound/python3", "RunServices.py"), {})
                self.assertIs(caught.exception, error)
                details.assert_called_once_with(500)
                self.assertIs(instance.launcher, instance.owned[0])
                self.assertEqual(instance.launcher["identity"], identity)
                self.assertNotIn("owner_runtime", instance.manifest)
                self.assertEqual(instance.manifest["process_attestation_failure"], dict(
                    stage="initial_spawn", category=category, errno=number))
                self.assertNotIn(secret, json.dumps(instance.manifest))
                self.assertEqual(process.events, [])
        partial = object.__new__(fixture.PublicProcessFixture)
        partial.root_owned = True
        for instance in (partial, self.make()):
            instance._details = Mock(side_effect=error)
            with self.assertRaises(type(error)) as caught:
                instance._read_process_details(500, stage="initial_spawn")
            self.assertIs(caught.exception, error)
            self.assertNotIn("process_attestation_failure", getattr(instance, "manifest", {}))
        self.assertFalse((self.root / "run").exists())

    def test_diagnostic_failures_surrogates_and_repetition_preserve_the_fence(self):
        secret = "private-diagnostic-marker"
        for target in ("hash", "summary_path", "comparison_path", "surrogate"):
            with self.subTest(target=target):
                instance = self.make()
                instance.root_owned = True
                command = ("/bound/python3", os.fsdecode(b"private-diagnostic-marker-\xff")
                           if target == "surrogate" else "RunServices.py")
                actual = dict(command=command if target in ("comparison_path", "surrogate") else
                              (command[0], secret), executable=command[0], cwd=str(self.root / "foreign"))
                error = OSError(5, secret)
                patcher = (patch.object(fixture.hashlib, "sha256", side_effect=ValueError(secret))
                           if target == "hash" else patch.object(Path, "resolve", side_effect=error)
                           if target in ("summary_path", "comparison_path") else contextlib.nullcontext())
                with patcher, self.assertRaises(OSError if target == "comparison_path" else
                                               fixture.FixtureError) as caught:
                    instance._require_process_details(actual, command)
                failure = instance.manifest["process_attestation_failure"]
                if target == "comparison_path":
                    self.assertIs(caught.exception, error)
                    self.assertEqual(failure, dict(stage="live_capture", category="os_error", errno=5))
                else:
                    self.assertEqual(str(caught.exception), "process differs from bound executable/argv/source directory")
                    self.assertEqual(failure["category"], "bound_mismatch")
                    if target == "hash":
                        self.assertIsNone(failure["actual_argv_sha256"])
                        self.assertIsNone(failure["expected_argv_sha256"])
                    elif target == "summary_path":
                        self.assertIsNone(failure["exe_equal"])
                        self.assertIsNone(failure["cwd_equal"])
                    else:
                        self.assertRegex(failure["actual_argv_sha256"], r"^[0-9a-f]{64}$")
                        self.assertEqual(failure["actual_argv_sha256"], failure["expected_argv_sha256"])
                self.assertNotIn(secret, json.dumps(instance.manifest))
                original = json.dumps(instance.manifest, sort_keys=True)
                instance._details = Mock(side_effect=PermissionError(13, secret))
                for _ in range(20):
                    with self.assertRaises(PermissionError):
                        instance._read_process_details(500, stage="live_capture")
                    self.assertIs(instance.manifest["process_attestation_failure"], failure)
                    self.assertEqual(json.dumps(instance.manifest, sort_keys=True), original)

    def test_live_detail_errors_keep_boundary_ownership_and_role_publication_order(self):
        for boundary in ("live", "capture"):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as temporary:
                error = FileNotFoundError(2, "private-live-detail-marker")
                details = Mock(side_effect=error)
                instance = self.make(config=config(Path(temporary)), details=details)
                self.directories(instance)
                identity = fixture.ProcessIdentity(900, 100, os.getpid(), 900, 900, "S")
                instance.launcher = dict(process=FakeProcess(900), identity=identity)
                instance.postgres = dict(process=FakeProcess(800))
                instance.owned = [instance.launcher, instance.postgres]
                owned = list(instance.owned)
                command = ("/bound/python3", "RunServices.py")
                if boundary == "live":
                    instance._inspect = Mock(return_value=identity)
                    with self.assertRaisesRegex(fixture.FixtureError, "fixture live process attestation changed"):
                        instance._attest_live(identity, command)
                    details.assert_called_once_with(900)
                else:
                    instance._rows = Mock(return_value=[dict(event="started", role="storage", pid=1000, attempt=0)])
                    instance.launcher_plan = types.SimpleNamespace(specs=(types.SimpleNamespace(
                        role="storage", command=("/bound/storage",)),))
                    instance._inspect = Mock(return_value=fixture.ProcessIdentity(1000, 2000, 900, 1000, 1000, "S"))
                    with self.assertRaises(FileNotFoundError) as caught:
                        instance._capture_roles()
                    self.assertIs(caught.exception, error)
                    details.assert_called_once_with(1000)
                self.assertEqual(instance.attestation_failed, boundary == "live")
                self.assertEqual(instance.owned, owned)
                self.assertEqual(instance.roles, {})
                self.assertNotIn("role_runtime", instance.manifest)
                self.assertEqual(instance.manifest["process_attestation_failure"], dict(
                    stage="live_capture", category="os_error", errno=2))
                self.assertNotIn("private-live-detail-marker", json.dumps(instance.manifest))
                self.assertTrue(all(not row["process"].events for row in owned))

    def test_changed_birth_refuses_to_signal_without_touching_process(self):
        process = FakeProcess(500)
        expected = fixture.ProcessIdentity(500, 123, os.getpid(), 500, 500, "S")
        actual = fixture.ProcessIdentity(500, 124, os.getpid(), 500, 500, "S")
        instance = self.make(inspect=Mock(return_value=actual))
        with self.assertRaisesRegex(fixture.FixtureError, "changed process identity"):
            instance._signal(dict(process=process, identity=expected), signal.SIGTERM)
        self.assertEqual(process.events, [])

    def test_literal_launcher_argv_owns_exact_six_roles_and_never_restarts(self):
        instance = self.make()
        command = instance.launcher_command()
        self.assertEqual(command[1], str(instance.config.repository / "tools/runtime/RunServices.py"))
        self.assertEqual(command[command.index("--restart-attempts") + 1], "0")
        self.assertEqual(command[command.index("--storage-workers") + 1], "4")
        self.assertEqual([command[i + 1] for i, value in enumerate(command) if value == "--room-node"],
                         ["room-a:20002", "room-b:20003"])
        for role in ("storage", "auth", "lobby", "gateway"):
            self.assertIn("--" + role + "-runtime-config", command)
        self.assertIn("--room-runtime-config", command)
        self.assertNotIn("pg_ctl", " ".join(command))

    def test_capture_uses_six_current_births_and_rejects_every_fault_or_restart(self):
        instance = self.make()
        instance.launcher = {"process": FakeProcess(900)}
        roles = ("storage", "auth", "room-a", "room-b", "lobby", "gateway")
        starts = [dict(event="started", role=role, pid=1000 + i, attempt=0)
                  for i, role in enumerate(roles)]
        rows = starts + [dict(event="stack_ready")]
        instance._rows = Mock(return_value=rows)
        instance.launcher_plan = types.SimpleNamespace(specs=tuple(types.SimpleNamespace(
            role=role, command=("/usr/bin/python3", role)) for role in roles))
        instance._details = lambda pid: dict(executable="/usr/bin/python3",
            command=("/usr/bin/python3", roles[pid - 1000]), cwd=str(instance.config.repository))
        instance._inspect = lambda pid: fixture.ProcessIdentity(pid, pid * 2, 900, pid, pid, "S")
        self.assertTrue(instance._capture_roles())
        self.assertEqual(tuple(instance.roles), roles)
        self.assertNotIn("process_attestation_failure", instance.manifest)
        self.assertEqual(len(instance.roles), 6)
        for event in ("unexpected_exit", "restart_scheduled", "restart_budget_admitted",
                      "degraded", "forced_kill", "join_timeout", "failure", "recovered"):
            with self.subTest(event=event):
                instance._rows.return_value = rows + [dict(event=event)]
                with self.assertRaises(fixture.FixtureError):
                    instance._capture_roles()
        instance._rows.return_value = rows + [dict(event="started", role="auth", pid=2000, attempt=1)]
        with self.assertRaises(fixture.FixtureError):
            instance._capture_roles()

    def test_running_sleep_state_changes_do_not_mean_pid_reuse(self):
        instance, identities, _ = self.running()
        old = identities[1002]
        identities[1002] = fixture.ProcessIdentity(old.pid, old.birth, old.parent,
                                                  old.group, old.session, "R")
        self.assertEqual(instance.snapshot()["roles"]["room-a"]["birth"], 2002)

    def test_snapshot_rechecks_same_birth_role_argv_executable_and_cwd(self):
        instance, identities, details = self.running()
        original = dict(details[1002])
        for name, value in (("command", ("/usr/bin/python3", "wrong-role")),
                            ("executable", "/bin/false"), ("cwd", "/different-source")):
            with self.subTest(field=name):
                details[1002] = dict(original, **{name: value})
                self.assertEqual(identities[1002].birth, 2002)
                with self.assertRaisesRegex(fixture.FixtureError, "live process attestation"):
                    instance.snapshot()
                self.assertTrue(instance.attestation_failed)
        details[1002] = original

    def test_snapshot_rechecks_same_birth_launcher_and_postgres_exec(self):
        instance, _, details = self.running()
        for pid in (900, 800):
            original = details[pid]
            details[pid] = dict(original, executable="/bin/false")
            with self.subTest(pid=pid), self.assertRaisesRegex(
                    fixture.FixtureError, "live process attestation"):
                instance.snapshot()
            details[pid] = original

    def test_snapshot_metadata_checks_cover_source_artifact_and_runtime(self):
        instance, _, _ = self.running()
        paths = [self.root / name for name in ("source.cpp", "ArenaLobby", "runtime.json")]
        for path in paths:
            path.write_bytes(b"pinned")
            instance._record_binding(path)
        original = {str(path): fixture.file_identity(path) for path in paths}
        for selected in paths:
            old = original[str(selected)]
            changed = fixture.FileIdentity(old.device, old.inode, old.size + 1,
                                           old.mtime_ns, old.ctime_ns)
            def identity(path):
                return changed if path == selected else original[str(path)]
            with self.subTest(path=selected.name), patch.object(fixture, "file_identity", side_effect=identity), \
                 self.assertRaisesRegex(fixture.FixtureError, "file attestation"):
                instance.snapshot()

    def test_every_pinned_stat_field_detects_drift(self):
        instance = self.make()
        original = fixture.FileIdentity(1, 2, 3, 4, 5)
        instance._bindings = {"source": dict(path=Path("/source"), identity=original,
                                           sha256="a" * 64, maximum=100)}
        for index, name in enumerate(("device", "inode", "size", "mtime_ns", "ctime_ns")):
            values = [1, 2, 3, 4, 5]
            values[index] += 1
            with self.subTest(field=name), patch.object(fixture, "file_identity",
                    return_value=fixture.FileIdentity(*values)), self.assertRaises(fixture.FixtureError):
                instance._attest_files()
        self.assertTrue(instance.attestation_failed)

    def test_snapshot_and_readiness_checks_never_hash_pinned_files(self):
        instance, _, _ = self.running()
        source = self.root / "source.cpp"
        source.write_bytes(b"pinned")
        instance._record_binding(source)
        with patch.object(fixture, "file_digest", side_effect=AssertionError("unexpected live hash")) as digest:
            instance._check()
            self.assertEqual(len(instance.snapshot()["roles"]), 6)
            digest.assert_not_called()

    def test_full_hash_occurs_before_launch_and_after_physical_drain(self):
        instance = self.make()
        instance.prepared = True
        instance._attest_files = Mock()
        instance._spawn = Mock(side_effect=RuntimeError("stop after preflight"))
        with self.assertRaisesRegex(RuntimeError, "stop after preflight"):
            instance.start()
        instance._attest_files.assert_called_once_with(full=True)
        running, _, _ = self.running()
        source = self.root / "source.cpp"
        source.write_bytes(b"pinned")
        running._record_binding(source)
        real_digest = fixture.file_digest
        def after_drain(path, maximum):
            self.assertTrue(all(owner["process"].poll() is not None for owner in running.owned))
            return real_digest(path, maximum)
        with patch.object(fixture, "file_digest", side_effect=after_drain) as digest:
            running.close()
            digest.assert_called_once_with(source, 512 * 1024 * 1024)
        self.assertTrue(running.closed)
        self.assertFalse(running.attestation_failed)

    def test_capacity_input_cannot_override_private_credentials_or_endpoints(self):
        instance = self.make(config=config(self.root, capacity_environment={"ARENA_JWT_KEY": "injected"}))
        source = instance.config.repository / "tools/runtime/RunServices.py"
        source.parent.mkdir(parents=True)
        source.write_text('NUMERIC_ENV = {"gateway": {"ARENA_MAX_CONNECTIONS": 65536}}\n'
                          'def arguments(argv): raise AssertionError("must reject before arguments")\n')
        instance._record_binding(source)
        with self.assertRaisesRegex(fixture.FixtureError, "cannot replace credentials"):
            instance._validate_launcher()
        instance._popen.assert_not_called()

    def test_preflight_executes_exact_pinned_source_without_loader_or_repository_write(self):
        instance = self.make()
        source = instance.config.repository / "tools/runtime/RunServices.py"
        source.parent.mkdir(parents=True)
        source.write_text('from types import SimpleNamespace\n'
            'NUMERIC_ENV = {"gateway": {"ARENA_MAX_CONNECTIONS": 65536}}\n'
            'def arguments(argv): return argv\n'
            'def configuration(args, environment):\n'
            '    roles = ("storage", "auth", "room-a", "room-b", "lobby", "gateway")\n'
            '    return SimpleNamespace(specs=tuple(SimpleNamespace(role=role,\n'
            '        command=("bound", role), environment={}) for role in roles))\n')
        cache = source.parent / "__pycache__"
        cache.mkdir()
        poison = cache / "RunServices.stale.pyc"
        poison.write_bytes(b"must never execute or overwrite cached code")
        instance._record_binding(source)
        before = {str(path): path.read_bytes() for path in source.parent.rglob("*") if path.is_file()}
        with patch.object(importlib.machinery.SourceFileLoader, "exec_module",
                          side_effect=AssertionError("cached loader must not run")) as loader:
            instance._validate_launcher()
            loader.assert_not_called()
        after = {str(path): path.read_bytes() for path in source.parent.rglob("*") if path.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(tuple(child.role for child in instance.launcher_plan.specs),
                         ("storage", "auth", "room-a", "room-b", "lobby", "gateway"))
        instance._popen.assert_not_called()

    def test_prepare_owns_foreground_pg_and_seed_without_launching_service_roles(self):
        processes = []
        def popen(command, **kwargs):
            process = FakeProcess(500 + len(processes))
            processes.append((command, kwargs, process))
            return process
        connections = []
        def connect(**kwargs):
            self.assertEqual(kwargs["host"], str(self.root / "run/socket"))
            connection = FakeConnection()
            connections.append(connection)
            return connection
        instance = self.make(popen=popen, connect=connect,
            inspect=lambda pid: fixture.ProcessIdentity(pid, pid * 2, os.getpid(), pid, pid, "S"),
            details=lambda pid: dict(executable=processes[pid - 500][0][0],
                command=processes[pid - 500][0], cwd=str(self.root / "run/data"
                    if Path(processes[pid - 500][0][0]).name == "postgres"
                    else processes[pid - 500][1]["cwd"])))
        instance._bind = Mock()
        instance._validate_launcher = Mock()
        seed = instance.prepare()
        self.assertEqual(len(seed.accounts), 2002)
        self.assertEqual([Path(row[0][0]).name for row in processes], ["initdb", "postgres", "python3"])
        pg = processes[1][0]
        self.assertIn("listen_addresses=", pg)
        self.assertIn("max_connections=32", pg)
        self.assertIn("unix_socket_permissions=0700", pg)
        self.assertEqual(instance.postgres["process"].pid, 501)
        self.assertIsNone(instance.launcher)
        self.assertEqual(instance.config.root.stat().st_mode & 0o777, 0o700)
        self.assertTrue(all(connection.closed for connection in connections))
        instance.close()
        self.assertTrue(instance.closed)
        self.assertEqual(processes[1][2].events[0], ("signal", 501, signal.SIGTERM))

    def test_close_signals_only_verified_launcher_then_postgres_never_room(self):
        instance = self.make()
        self.directories(instance)
        events = []
        instance.launcher = dict(role="launcher", process=FakeProcess(900, events),
            identity=fixture.ProcessIdentity(900, 100, os.getpid(), 900, 900, "S"))
        instance.postgres = dict(role="postgres", process=FakeProcess(800, events),
            identity=fixture.ProcessIdentity(800, 101, os.getpid(), 800, 800, "S"))
        instance.owned = [instance.launcher, instance.postgres]
        instance.roles = {"room-a": fixture.ProcessIdentity(1000, 200, 900, 1000, 1000, "S")}
        instance._rows = Mock(return_value=[dict(event="stopped", role=role) for role in
            ("storage", "auth", "room-a", "room-b", "lobby", "gateway")])
        def inspect(pid):
            if pid == 1000:
                raise FileNotFoundError()
            return instance.launcher["identity"] if pid == 900 else instance.postgres["identity"]
        instance._inspect = inspect
        instance.close()
        self.assertEqual([row for row in events if row[0] == "signal"],
                         [("signal", 900, signal.SIGTERM), ("signal", 800, signal.SIGTERM)])
        self.assertLess(events.index(("wait", 900)), events.index(("signal", 800, signal.SIGTERM)))

    def test_post_popen_launcher_inspection_failure_blocks_pg_cleanup(self):
        events = []
        launcher = FakeProcess(900, events)
        instance = self.make(popen=Mock(return_value=launcher),
                             inspect=Mock(side_effect=PermissionError("proc unavailable")))
        self.directories(instance)
        postgres = dict(role="postgres", process=FakeProcess(800, events),
            identity=fixture.ProcessIdentity(800, 101, os.getpid(), 800, 800, "S"))
        instance.postgres = postgres
        instance.owned.append(postgres)
        foreign = self.root / "foreign-evidence"
        foreign.write_text("preserve")
        with self.assertRaises(PermissionError):
            instance._spawn("launcher", ("/usr/bin/python3", "RunServices.py"), {})
        self.assertIs(instance.launcher, instance.owned[-1])
        self.assertIsNone(instance.launcher["identity"])
        with self.assertRaisesRegex(fixture.FixtureError, "cleanup incomplete"):
            instance.close()
        self.assertFalse(instance.closed)
        self.assertEqual(events, [])
        self.assertIsNone(postgres["process"].poll())
        self.assertEqual(foreign.read_text(), "preserve")
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {"run", "foreign-evidence"})

    def test_unresolved_live_tool_is_checked_before_any_pg_signal(self):
        instance = self.make()
        self.directories(instance)
        events = []
        postgres = dict(role="postgres", process=FakeProcess(800, events),
            identity=fixture.ProcessIdentity(800, 101, os.getpid(), 800, 800, "S"))
        tool = dict(role="migration", process=FakeProcess(700, events), identity=None)
        instance.postgres = postgres
        instance.owned = [postgres, tool]
        with self.assertRaisesRegex(fixture.FixtureError, "cleanup incomplete"):
            instance.close()
        self.assertFalse(instance.closed)
        self.assertEqual(events, [])
        self.assertIsNone(postgres["process"].poll())

    def test_exited_tool_with_live_private_descendant_blocks_pg_cleanup(self):
        descendant = fixture.ProcessIdentity(701, 300, 1, 700, 700, "S")
        groups = Mock(side_effect=lambda identity: (descendant,) if identity.pid == 700 else ())
        instance = self.make(groups=groups)
        self.directories(instance)
        events = []
        postgres = dict(role="postgres", process=FakeProcess(800, events),
            identity=fixture.ProcessIdentity(800, 101, os.getpid(), 800, 800, "S"))
        tool = dict(role="migration", process=FakeProcess(700, events),
            identity=fixture.ProcessIdentity(700, 200, os.getpid(), 700, 700, "S"))
        tool["process"].returncode = 0
        instance.postgres = postgres
        instance.owned = [postgres, tool]
        with self.assertRaisesRegex(fixture.FixtureError, "cleanup incomplete"):
            instance.close()
        self.assertFalse(instance.closed)
        self.assertEqual([event for event in events if event[0] == "signal"], [])
        groups.assert_called_once_with(tool["identity"])
        self.assertIsNone(postgres["process"].poll())

    def test_foreign_preexisting_root_is_never_written_by_cleanup(self):
        instance = self.make()
        instance.config.root.mkdir(mode=0o700)
        marker = instance.config.root / "foreign-evidence"
        marker.write_text("preserve")
        with self.assertRaises(FileExistsError):
            instance.__enter__()
        self.assertEqual(list(instance.config.root.iterdir()), [marker])
        self.assertEqual(marker.read_text(), "preserve")
        with self.assertRaisesRegex(fixture.FixtureError, "not fixture-owned"):
            instance._spawn("launcher", ("/usr/bin/python3", "RunServices.py"), {})
        self.assertEqual(list(instance.config.root.iterdir()), [marker])
        instance._popen.assert_not_called()

    def test_context_preparation_failure_still_invokes_owned_cleanup(self):
        instance = self.make()
        instance.prepare = Mock(side_effect=fixture.FixtureError("fixed failure"))
        instance.close = Mock()
        with self.assertRaisesRegex(fixture.FixtureError, "fixed failure"):
            instance.__enter__()
        instance.close.assert_called_once_with()
        instance._popen.assert_not_called()

    def observation(self, **changes):
        values = {"ARENA_NORMAL_ACK_CAPTURE": "1", "ARENA_NORMAL_ACK_OPERATIONS_PORT": "49999",
                  "ARENA_NORMAL_ACK_REPORT_DIR": str(self.root / "run/observations"),
                  "ARENA_NORMAL_ACK_RUN_NONCE": "a" * 32, "ARENA_NORMAL_ACK_SOURCE_PIN": "b" * 64}
        values.update(changes)
        return values

    def test_observation_mapping_is_copied_frozen_and_has_a_literal_closed_whitelist(self):
        names = ("ARENA_NORMAL_ACK_CAPTURE", "ARENA_NORMAL_ACK_OPERATIONS_PORT",
                 "ARENA_NORMAL_ACK_REPORT_DIR", "ARENA_NORMAL_ACK_RUN_NONCE", "ARENA_NORMAL_ACK_SOURCE_PIN")
        self.assertEqual(fixture.OBSERVATION_ENV, names)
        values = self.observation()
        c = config(self.root, observation_environment=values)
        original = dict(values)
        values["ARENA_NORMAL_ACK_RUN_NONCE"] = "c" * 32
        self.assertEqual(dict(c.observation_environment), original)
        with self.assertRaises(TypeError):
            c.observation_environment["ARENA_NORMAL_ACK_CAPTURE"] = "0"
        for name in ("ARENA_OPERATIONS_TOKEN", "ARENA_JWT_KEY", "ARENA_LOBBY_PORT",
                     "ARENA_MAX_CONNECTIONS", "LD_PRELOAD", "ARENA_NORMAL_ACK_UNKNOWN"):
            with self.subTest(name=name), self.assertRaisesRegex(fixture.FixtureError, "cannot replace"):
                config(self.root, observation_environment={name: "injected"})

    def test_observation_output_is_ready_before_first_popen_and_rechecked_at_start(self):
        instance = self.make(config=config(self.root, observation_environment=self.observation()))
        output = Path(instance.config.observation_environment["ARENA_NORMAL_ACK_REPORT_DIR"])
        def before_tools():
            self.assertTrue(output.is_dir())
            self.assertEqual(output.stat().st_mode & 0o7777, 0o700)
            self.assertEqual(output.stat().st_uid, os.geteuid())
            raise fixture.FixtureError("stop before first tool")
        instance._bind = Mock(side_effect=before_tools)
        with self.assertRaisesRegex(fixture.FixtureError, "stop before first tool"):
            instance.prepare()
        instance._popen.assert_not_called()
        instance.prepared = True
        instance._attest_files = Mock()
        instance._spawn = Mock()
        output.chmod(0o755)
        with self.assertRaises(fixture.FixtureError):
            instance.start()
        instance._spawn.assert_not_called()
        instance._popen.assert_not_called()

    def test_observation_is_separate_from_pg_capacity_and_owned_operations_token(self):
        instance = self.make(config=config(self.root, capacity_environment={"ARENA_MAX_CONNECTIONS": "3000"},
                                         observation_environment=self.observation()))
        self.directories(instance)
        original_nonce = instance.nonce
        instance._observation_environment(prepare=True)
        environment = instance._launcher_environment()
        for name, value in self.observation().items():
            self.assertEqual(environment[name], value)
            self.assertNotIn(name, instance.environment())
        self.assertEqual(environment["ARENA_OPERATIONS_TOKEN"], instance.tokens["ARENA_OPERATIONS_TOKEN"])
        self.assertEqual(environment["ARENA_MAX_CONNECTIONS"], "3000")
        self.assertEqual(instance.nonce, original_nonce)
        self.assertFalse(set(instance.config.observation_environment) & set(instance.config.capacity_environment))
        instance._popen.assert_not_called()

    def test_disabled_observation_ignores_unused_values_without_creating_output(self):
        for capture in (None, "0", "0000000000"):
            values = self.observation(ARENA_NORMAL_ACK_OPERATIONS_PORT="invalid",
                                      ARENA_NORMAL_ACK_REPORT_DIR="relative/unused",
                                      ARENA_NORMAL_ACK_RUN_NONCE="UPPERCASE", ARENA_NORMAL_ACK_SOURCE_PIN="")
            if capture is None:
                values.pop("ARENA_NORMAL_ACK_CAPTURE")
            else:
                values["ARENA_NORMAL_ACK_CAPTURE"] = capture
            instance = self.make(config=config(self.root, observation_environment=values))
            environment = instance._launcher_environment()
            expected = {} if capture is None else {"ARENA_NORMAL_ACK_CAPTURE": capture}
            self.assertEqual({name: environment[name] for name in fixture.OBSERVATION_ENV if name in environment}, expected)
            self.assertFalse(instance.config.root.exists())
            instance._popen.assert_not_called()

    def test_observation_rejects_all_thirteen_port_collisions_and_finite_grammar(self):
        invalid = list(config(self.root).ports.values()) + [0, 65536, "", "+49999", " 49999", "４９９９９", None]
        for value in invalid:
            text = str(value) if type(value) is int else value
            instance = self.make(config=config(self.root, observation_environment=self.observation(
                ARENA_NORMAL_ACK_OPERATIONS_PORT=text)))
            with self.subTest(value=value), self.assertRaises(fixture.FixtureError):
                instance._observation_environment(prepare=True)
            instance._popen.assert_not_called()
        for value in ("2", "true", "-1", "１", "0" * 11, None):
            instance = self.make(config=config(self.root, observation_environment=self.observation(
                ARENA_NORMAL_ACK_CAPTURE=value)))
            with self.subTest(value=value), self.assertRaises(fixture.FixtureError):
                instance._observation_environment(prepare=True)
            instance._popen.assert_not_called()

    def test_observation_rejects_foreign_paths_resource_subtrees_and_symlinks(self):
        foreign = self.root / "foreign"
        foreign.mkdir(mode=0o700)
        marker = foreign / "preserve"
        marker.write_text("unchanged")
        instance = self.make(config=config(self.root, observation_environment=self.observation()))
        self.directories(instance)
        alias = instance.config.root / "alias"
        alias.symlink_to(foreign, target_is_directory=True)
        bad = (str(foreign), str(alias), str(instance.config.root),
               *(str(instance.config.root / name / "reports") for name in ("logs", "state", "socket", "config", "data")),
               str(instance.config.root) + "/./reports", str(instance.config.root / "reports") + "/")
        for value in bad:
            other = self.make(config=config(self.root, observation_environment=self.observation(
                ARENA_NORMAL_ACK_REPORT_DIR=value)))
            other.root_owned = True
            with self.subTest(value=value), self.assertRaises(fixture.FixtureError):
                other._observation_environment(prepare=True)
            other._popen.assert_not_called()
        self.assertEqual(marker.read_text(), "unchanged")
        self.assertEqual(list(foreign.iterdir()), [marker])

    def test_observation_hex_and_directory_modes_are_validated_without_spawn(self):
        instance = self.make(config=config(self.root, observation_environment=self.observation()))
        self.directories(instance)
        instance._observation_environment(prepare=True)
        output = Path(self.observation()["ARENA_NORMAL_ACK_REPORT_DIR"])
        for name, length in (("ARENA_NORMAL_ACK_RUN_NONCE", 32), ("ARENA_NORMAL_ACK_SOURCE_PIN", 64)):
            for value in ("0" * length, "A" * length, "g" * length, "a" * (length + 1), None):
                other = self.make(config=config(self.root, observation_environment=self.observation(**{name: value})))
                other.root_owned = True
                with self.subTest(name=name, value=value), self.assertRaisesRegex(fixture.FixtureError, name):
                    other._observation_environment()
                other._popen.assert_not_called()
        for mode in (0o755, 0o1700):
            output.chmod(mode)
            with self.assertRaises(fixture.FixtureError):
                instance._observation_environment()
        output.chmod(0o700)
        self.assertEqual(instance._observation_environment(), self.observation())

    def test_capacity_whitelist_cannot_be_used_as_an_observation_side_channel(self):
        instance = self.make(config=config(self.root, capacity_environment={"ARENA_NORMAL_ACK_CAPTURE": "1"}))
        source = instance.config.repository / "tools/runtime/RunServices.py"
        source.parent.mkdir(parents=True)
        source.write_text('NUMERIC_ENV = {"gateway": {"ARENA_MAX_CONNECTIONS": 65536}}\n'
                          'def arguments(argv): raise AssertionError("must reject before arguments")\n')
        instance._record_binding(source)
        with self.assertRaisesRegex(fixture.FixtureError, "cannot replace credentials"):
            instance._validate_launcher()
        instance._popen.assert_not_called()


    def test_pg_spawn_accepts_only_checkout_or_owned_data_directory(self):
        for index, location in enumerate(("repository", "data", "foreign")):
            with self.subTest(location=location), tempfile.TemporaryDirectory() as temporary:
                c = config(Path(temporary))
                cwd = c.repository if location == "repository" else c.root / location
                process = FakeProcess(500)
                identity = fixture.ProcessIdentity(500, 123, os.getpid(), 500, 500, "S")
                command = (str(c.pg_bin / "postgres"), "-D", str(c.root / "data"))
                instance = self.make(config=c, popen=Mock(return_value=process),
                    inspect=Mock(return_value=identity), details=Mock(return_value=dict(
                        executable=command[0], command=command, cwd=str(cwd))))
                self.directories(instance)
                if location == "foreign":
                    with self.assertRaises(fixture.FixtureError):
                        instance._spawn("postgres", command, {})
                else:
                    owned = instance._spawn("postgres", command, {})
                    self.assertEqual(owned["details"]["cwd"], str(cwd))
                self.assertEqual(len(instance.owned), 1)

    def test_live_pg_must_have_entered_private_data_directory(self):
        instance, identities, details = self.running()
        self.assertEqual(instance.snapshot()["postgres"]["birth"], identities[800].birth)
        details[800]["cwd"] = str(instance.config.repository)
        with self.assertRaises(fixture.FixtureError):
            instance.snapshot()
        self.assertTrue(instance.attestation_failed)

    def test_data_directory_does_not_relax_service_or_launcher_identity(self):
        instance, identities, details = self.running()
        for pid in (900, 1000):
            original = details[pid]["cwd"]
            details[pid]["cwd"] = str(instance.config.root / "data")
            with self.assertRaises(fixture.FixtureError):
                instance.snapshot()
            details[pid]["cwd"] = original

    def test_pg_data_directory_keeps_exact_executable_argv_and_birth_checks(self):
        instance, identities, details = self.running()
        original = dict(details[800])
        for field, value in (("command", ("/foreign/postgres",)),
                             ("executable", "/foreign/postgres"),
                             ("cwd", str(instance.config.root / "foreign"))):
            details[800] = dict(original, **{field: value})
            with self.assertRaises(fixture.FixtureError):
                instance.snapshot()
        details[800] = original
        identities[800] = fixture.ProcessIdentity(800, 102, os.getpid(), 800, 800, "S")
        with self.assertRaises(fixture.FixtureError):
            instance.snapshot()

if __name__ == "__main__":
    unittest.main()

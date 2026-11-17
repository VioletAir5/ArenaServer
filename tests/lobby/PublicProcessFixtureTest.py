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
                command=processes[pid - 500][0], cwd=str(processes[pid - 500][1]["cwd"])))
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


if __name__ == "__main__":
    unittest.main()

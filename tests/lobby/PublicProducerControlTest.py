"""Pure producer wire/ownership tests; real socket and Popen constructors are denied."""
from dataclasses import replace
import errno
import hashlib
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import PublicProducerControl as control
from PublicProcessFixture import ProcessIdentity

S = 1_000_000_000
NONCE, SOURCE, BOOT = b"\x11" * 16, b"\x22" * 32, b"\x33" * 16


def literal_takeover(pid, birth, parent, uid, mono=2 * S):
    raw = bytearray(128)
    raw[:8] = bytes.fromhex("4152485000010001")
    struct.pack_into("!QQIIQ", raw, 8, pid, birth, uid, 1, mono)
    raw[40:56] = BOOT
    struct.pack_into("!IIHHIQI", raw, 56, 0x7f000001, 0x7f000001, 32001, 32002,
                     1, parent, uid)
    return bytes(raw)


def literal_normal(lobby, *, start=12 * S):
    raw = bytearray(208)
    raw[:8] = b"NACKCTL1"
    struct.pack_into("!HB", raw, 8, 1, 1)
    raw[16:32], raw[32:64] = NONCE, SOURCE
    struct.pack_into("!QQIIQ", raw, 64, lobby.pid, lobby.birth, 1000, 1200, 50_000_000)
    struct.pack_into("!I", raw, 96, 7)
    struct.pack_into("!7Q", raw, 104, 1_200_000, 0, 1_200_000, 1000, 0, 0, 0)
    struct.pack_into("!4Q", raw, 160, start - 10 * S, start, start + 60 * S, start + 90 * S)
    return bytes(raw)


def literal_result(binding, *, complete=False):
    raw = bytearray(8192)
    raw[:8] = bytes.fromhex("4152485000010003")
    raw[8:24], raw[24:56], raw[56:72] = NONCE, SOURCE, BOOT
    struct.pack_into("!4Q", raw, 72, binding.producer_pid, binding.producer_birth,
                     binding.start_ns, binding.end_ns)
    # A valid incomplete diagnostic: one written reply and no live credit.
    count = 6_000_000 if complete else 1
    struct.pack_into("!5I", raw, 104, 0 if complete else 17, 0, 31 if complete else 15, 0, 1)
    scalars = [count] * 4 + [0] * 16
    struct.pack_into("!20Q", raw, 128, *scalars)
    # All PUBLIC replies may be known ERR_DUPLICATE_REQUEST; never implies AH admission.
    struct.pack_into("!Q", raw, 352 + 5 * 8, count)
    for index in range(128):
        sequence = index + 1 if index < 64 else 6_000_000 - 127 + index
        if sequence <= count:
            due = binding.start_ns + (sequence - 1) * 10_000
            struct.pack_into("!IIQQQ", raw, 512 + index * 32, sequence, 0, due, due, due + 1)
    return bytes(raw)


class FakeSocket:
    family = socket.AF_UNIX

    def __init__(self, descriptor, events, incoming=b""):
        self.descriptor, self.events = descriptor, events
        self.incoming = bytearray(incoming)
        self.written = bytearray()
        self.closed, self.waits = False, []
        self.on_recv = self.on_send = None
        self.chunk = 7
        self.close_error = False

    def fileno(self):
        return -1 if self.closed else self.descriptor

    def settimeout(self, value):
        self.waits.append(value)

    def recv(self, count):
        if self.on_recv:
            self.on_recv()
        value = self.incoming[:min(count, self.chunk)]
        del self.incoming[:len(value)]
        return bytes(value)

    def send(self, value):
        if self.on_send:
            self.on_send()
        count = min(self.chunk, len(value))
        self.written.extend(value[:count])
        return count

    def close(self):
        self.events.append(("close-fd", self.descriptor))
        if self.close_error:
            raise OSError("injected close failure")
        self.closed = True

    def shutdown(self, *_):
        raise AssertionError("no shutdown allowed")


class FakeTcp(FakeSocket):
    family = socket.AF_INET

    def getsockopt(self, level, option):
        return {socket.SO_TYPE: socket.SOCK_STREAM, socket.SO_PROTOCOL: socket.IPPROTO_TCP,
                socket.SO_ERROR: 0}[option]

    def getsockname(self):
        return "127.0.0.1", 32001

    def getpeername(self):
        return "127.0.0.1", 32002


class FakeProcess:
    def __init__(self, events, pid=42001):
        self.pid, self.events = pid, events
        self.returncode = None
        self.exit_code = 1
        self.block_wait = False
        self.signals = []

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.events.append(("wait", self.pid))
        if self.block_wait and self.returncode is None:
            raise subprocess.TimeoutExpired("producer", timeout)
        if self.returncode is None:
            self.returncode = self.exit_code
        return self.returncode

    def send_signal(self, value):
        self.events.append(("signal", self.pid, value))
        self.signals.append(value)
        self.returncode = -value


class PublicProducerControlTest(unittest.TestCase):
    def setUp(self):
        for module, name in ((socket, "socket"), (subprocess, "Popen"), (os, "kill"), (os, "killpg")):
            guard = patch.object(module, name, side_effect=AssertionError("real constructor denied"))
            guard.start()
            self.addCleanup(guard.stop)
        self.temporary = tempfile.TemporaryDirectory(prefix="arena-producer-control-pure-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo, self.private = self.root / "repo", self.root / "fixture"
        self.repo.mkdir()
        self.private.mkdir(mode=0o700)
        (self.private / "logs").mkdir(mode=0o700)
        self.elf = self.root / "producer"
        self.elf.write_bytes(b"\x7fELFfake-pinned-unit-artifact")
        self.elf.chmod(0o700)
        (self.repo / "source.cpp").write_bytes(b"literal source pin")
        self.config = control.ProducerConfig(self.elf, self.repo, self.private,
            hashlib.sha256(self.elf.read_bytes()).hexdigest(),
            {"source.cpp": hashlib.sha256((self.repo / "source.cpp").read_bytes()).hexdigest()}, NONCE, SOURCE)
        self.events, self.now = [], [2 * S]
        self.process = FakeProcess(self.events)
        parent = os.getpid()
        self.child = ProcessIdentity(self.process.pid, 9101, parent, self.process.pid, self.process.pid, "S")
        self.controller = ProcessIdentity(parent, 8101, os.getppid(), os.getpgrp(), os.getsid(0), "S")
        self.lobby = ProcessIdentity(43001, 7101, 43000, 43001, 43001, "S")
        self.tcp = FakeTcp(31, self.events)
        self.parent_control = FakeSocket(32, self.events, literal_takeover(
            self.child.pid, self.child.birth, parent, os.geteuid()))
        self.child_control = FakeSocket(33, self.events)
        self.peer = SimpleNamespace(socket=self.tcp, handed_off=False)
        self.cohort = SimpleNamespace(players={101: SimpleNamespace(peer=self.peer)},
                                      handoff_fd=self.handoff, retire_hot_duplicate=self.retire)
        self.room = SimpleNamespace(room=51, incarnation=61, members=(101, 102), snapshot={
            "room": 51, "incarnation": 61, "limit": 1000,
            "players": {101: {"session": 201, "epoch": 301}, 102: {"session": 202, "epoch": 302}}})
        self.command = (str(self.elf), "--socket-fd", "31", "--control-fd", "33")
        self.owner = control.PublicProducerControl(self.config, 300 * S,
            popen=self.spawn, socketpair=self.socketpair, inspect=self.inspect, details=self.details,
            groups=lambda _: (), uid=lambda _: os.geteuid(), fd_link=lambda pid, fd: "socket:" + str(fd),
            boot=lambda: BOOT, now_ns=lambda: self.now[0])
        self.addCleanup(self.release_fake_owners)

    def release_fake_owners(self):
        # These are only fake owners. Preserve no actual socket/process state.
        self.parent_control.close_error = self.child_control.close_error = False
        self.process.returncode = 1
        if self.owner.process is not None and self.owner.identity is None:
            self.owner.identity = self.child
        try:
            self.owner.close()
        except Exception:
            if self.owner.log_fd is not None:
                os.close(self.owner.log_fd)
                self.owner.log_fd = None

    def handoff(self, player):
        self.assertEqual(player, 101)
        self.assertFalse(self.peer.handed_off)
        self.peer.handed_off = True
        self.events.append(("handoff-fence", 31))
        return 31

    def retire(self):
        self.assertIsNotNone(self.owner.takeover)
        self.assertIsNotNone(self.owner.identity)
        self.events.append(("retire-parent", 31))
        self.tcp.close()

    def socketpair(self, domain, kind):
        self.assertEqual((domain, kind), (socket.AF_UNIX, socket.SOCK_STREAM))
        return self.parent_control, self.child_control

    def spawn(self, command, **settings):
        self.events.append(("spawn", self.process.pid))
        self.assertTrue(self.peer.handed_off)
        self.assertFalse(self.tcp.closed)
        self.assertEqual(command, self.command)
        self.assertEqual(settings["pass_fds"], (31, 33))
        self.assertTrue(settings["close_fds"] and settings["start_new_session"])
        self.assertEqual(settings["cwd"], self.repo)
        self.assertEqual(settings["stdout"], self.owner.log_fd)
        self.assertEqual(settings["stderr"], self.owner.log_fd)
        self.assertEqual(settings["stdin"], subprocess.DEVNULL)
        self.assertFalse(any(k.startswith("ARENA_") or k in ("LD_PRELOAD", "LD_AUDIT")
                             for k in settings["env"]))
        return self.process

    def inspect(self, pid):
        if pid == self.child.pid:
            if self.process.returncode is not None:
                raise FileNotFoundError("fake child has been reaped")
            return self.child
        return self.controller if pid == self.controller.pid else self.lobby

    def details(self, pid):
        self.assertEqual(pid, self.child.pid)
        return dict(executable=str(self.elf), cwd=str(self.repo), command=self.command)

    def begin(self):
        self.owner.start(self.cohort, 101)
        return self.owner.send_go(literal_normal(self.lobby), self.lobby, self.room)

    def test_literal_takeover_offsets_reserved_and_clock(self):
        raw = literal_takeover(42001, 9101, os.getpid(), os.geteuid())
        value = control.decode_takeover(raw)
        self.assertEqual((value.pid, value.birth, value.boot, value.endpoint.peer_port),
                         (42001, 9101, BOOT, 32002))
        for offset in (0, 4, 6, 84, 127):
            changed = bytearray(raw)
            changed[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(control.ProducerError):
                control.decode_takeover(bytes(changed))
        changed = bytearray(raw)
        struct.pack_into("!I", changed, 68, 7)
        with self.assertRaises(control.ProducerError):
            control.decode_takeover(bytes(changed))

    def test_literal_go_all_offsets_match_actual_argc5_protocol(self):
        binding = self.begin()
        actual = bytes(self.parent_control.written)
        expected = bytearray(256)
        expected[:8] = bytes.fromhex("4152485000010002")
        expected[8:24], expected[24:56], expected[56:72] = NONCE, SOURCE, BOOT
        struct.pack_into("!8Q", expected, 72, os.getpid(), 8101, 43001, 7101, 42001, 9101, 12 * S, 72 * S)
        struct.pack_into("!IIHH8QI", expected, 136, 0x7f000001, 0x7f000001, 32001, 32002,
                         51, 61, 101, 201, 301, 102, 202, 302, 1000)
        self.assertEqual(actual, bytes(expected))
        self.assertEqual(binding.end_ns - binding.start_ns, 60 * S)
        self.assertLess(self.events.index(("handoff-fence", 31)), self.events.index(("spawn", 42001)))
        self.assertGreater(self.events.index(("retire-parent", 31)), self.events.index(("spawn", 42001)))

    def test_result_complete_public_errors_are_not_actual_ah_acceptance(self):
        binding = self.begin()
        result = control.decode_result(literal_result(binding, complete=True), binding)
        self.assertTrue(result.transport_complete)
        self.assertEqual(result.public_errors[5], 6_000_000)
        self.assertEqual(result.samples[63][0], 64)
        self.assertEqual(result.samples[64][0], 5_999_937)
        self.assertEqual(result.samples[-1][0], 6_000_000)
        self.assertFalse(hasattr(result, "ah_pass"))
        with self.assertRaises(TypeError):
            result.counts["written"] = 0

    def test_result_accepts_capacity_budget_for_the_original_window(self):
        binding = self.begin()
        raw = bytearray(literal_result(binding, complete=True))
        struct.pack_into("!I", raw, 120, 131_072)
        result = control.decode_result(bytes(raw), binding)
        self.assertTrue(result.transport_complete)
        self.assertEqual(result.peak_outstanding, 131_072)

    def test_result_rejects_binding_reserved_conservation_and_missing_sample(self):
        binding = self.begin()
        raw = literal_result(binding)
        for offset in (8, 24, 56, 80, 124, 424, 4608, 516):
            changed = bytearray(raw)
            changed[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(control.ProducerError):
                control.decode_result(bytes(changed), binding)
        changed = bytearray(raw)
        struct.pack_into("!Q", changed, 128 + 3 * 8, 2)
        with self.assertRaises(control.ProducerError):
            control.decode_result(bytes(changed), binding)
        changed = bytearray(raw)
        changed[512:544] = bytes(32)
        with self.assertRaises(control.ProducerError):
            control.decode_result(bytes(changed), binding)

    def test_popen_and_fd_owners_registered_before_birth_inspection_fails(self):
        def failed(pid):
            self.assertIs(self.owner.process, self.process)
            self.assertIs(self.owner.control, self.parent_control)
            self.assertIsNotNone(self.owner.log_fd)
            raise OSError("birth unavailable")
        self.owner._inspect = failed
        with self.assertRaises(OSError):
            self.owner.start(self.cohort, 101)
        self.assertIs(self.owner.process, self.process)
        self.assertFalse(self.owner.parent_retired)
        with self.assertRaisesRegex(control.ProducerError, "owner retained"):
            self.owner.close()
        self.assertEqual(self.process.signals, [])
        self.assertFalse(self.owner.reaped)
        self.assertFalse(self.tcp.closed)

    def test_takeover_wrong_birth_never_retires_hot_duplicate(self):
        # TAKEOVER has no nonce; GO/RESULT tests independently check that binding.
        self.parent_control.incoming[16] ^= 1
        with self.assertRaises(control.ProducerError):
            self.owner.start(self.cohort, 101)
        self.assertFalse(self.owner.parent_retired)
        self.assertFalse(self.tcp.closed)
        self.owner.close()
        self.assertEqual(self.process.signals, [signal.SIGTERM])

    def test_changed_child_argv_before_takeover_cannot_close_parent_socket(self):
        self.owner._details = lambda _: dict(executable=str(self.elf), cwd=str(self.repo),
                                             command=(str(self.elf), "31", "33"))
        with self.assertRaises(control.ProducerError):
            self.owner.start(self.cohort, 101)
        self.assertFalse(self.owner.parent_retired)
        with self.assertRaises(control.ProducerError):
            self.owner.close()
        self.assertEqual(self.process.signals, [])

    def test_takeover_partial_reads_cannot_refresh_absolute_deadline(self):
        self.parent_control.on_recv = lambda: self.now.__setitem__(0, self.now[0] + S)
        with self.assertRaisesRegex(control.ProducerError, "absolute fixture deadline"):
            self.owner.start(self.cohort, 101)
        self.assertFalse(self.owner.parent_retired)
        self.assertTrue(self.parent_control.incoming)

    def test_go_uses_actual_bound_normal_reply_no_clock_or_count_override(self):
        self.owner.start(self.cohort, 101)
        raw = literal_normal(self.lobby)
        for offset in (16, 32, 64, 72, 80, 84, 88, 160, 168, 176, 184, 192):
            changed = bytearray(raw)
            changed[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(control.ProducerError):
                self.owner.send_go(bytes(changed), self.lobby, self.room)
        self.assertFalse(self.owner.go_attempted)
        self.assertEqual(self.parent_control.written, b"")
        self.owner.send_go(raw, self.lobby, self.room)
        with self.assertRaises(control.ProducerError):
            self.owner.send_go(raw, self.lobby, self.room)

    def test_go_checks_current_lobby_birth_and_real_canonical_member_zero(self):
        self.owner.start(self.cohort, 101)
        wrong = replace(self.lobby, birth=self.lobby.birth + 1)
        with self.assertRaises(control.ProducerError):
            self.owner.send_go(literal_normal(wrong), wrong, self.room)
        wrong_room = SimpleNamespace(**vars(self.room))
        wrong_room.members = (102, 101)
        with self.assertRaises(control.ProducerError):
            self.owner.send_go(literal_normal(self.lobby), self.lobby, wrong_room)
        self.assertFalse(self.owner.go_attempted)

    def test_late_go_and_partial_write_cannot_retime_or_send_second_go(self):
        self.owner.start(self.cohort, 101)
        self.now[0] = 12 * S
        with self.assertRaisesRegex(control.ProducerError, "late or rebased"):
            self.owner.send_go(literal_normal(self.lobby), self.lobby, self.room)
        self.now[0] = 2 * S
        self.parent_control.on_send = lambda: self.now.__setitem__(0, self.now[0] + S)
        with self.assertRaisesRegex(control.ProducerError, "absolute fixture deadline"):
            self.owner.send_go(literal_normal(self.lobby), self.lobby, self.room)
        self.assertTrue(self.owner.go_attempted)
        self.assertTrue(self.parent_control.written)
        with self.assertRaises(control.ProducerError):
            self.owner.send_go(literal_normal(self.lobby), self.lobby, self.room)

    def test_result_eof_wait_and_group_proof_precede_return_and_fixture_close(self):
        binding = self.begin()
        self.now[0] = 73 * S
        self.parent_control.incoming.extend(literal_result(binding))
        result = self.owner.finish()
        self.events.append(("fixture-close",))
        self.assertFalse(result.transport_complete)
        self.assertTrue(self.owner.closed and self.owner.reaped and self.owner.eof)
        self.assertIsNone(self.owner.control)
        self.assertIsNone(self.owner.log_fd)
        self.assertLess(self.events.index(("wait", 42001)), self.events.index(("fixture-close",)))
        self.assertEqual(self.process.signals, [])
        self.owner.close()

    def test_eof_before_result_cannot_be_retried_into_a_later_success(self):
        binding = self.begin()
        self.now[0] = 73 * S
        self.parent_control.incoming.extend(literal_result(binding)[:17])
        with self.assertRaisesRegex(control.ProducerError, "before complete frame"):
            self.owner.finish()
        self.parent_control.incoming = bytearray(literal_result(binding))
        with self.assertRaisesRegex(control.ProducerError, "only once"):
            self.owner.finish()
        self.assertFalse(self.owner.closed)

    def test_extra_after_fixed_result_is_a_protocol_failure(self):
        binding = self.begin()
        self.now[0] = 73 * S
        self.parent_control.incoming = bytearray(literal_result(binding) + b"x")
        with self.assertRaisesRegex(control.ProducerError, "after fixed RESULT"):
            self.owner.finish()
        self.assertFalse(self.owner.closed)

    def test_remaining_original_fixture_guard_is_not_child_new_300s(self):
        self.owner.deadline = 101 * S  # NORMAL tail102s does not fit this original remaining guard.
        self.owner.start(self.cohort, 101)
        with self.assertRaisesRegex(control.ProducerError, "original schedule"):
            self.owner.send_go(literal_normal(self.lobby), self.lobby, self.room)
        self.assertFalse(self.owner.go_attempted)

    def test_live_unknown_group_blocks_closed_even_after_direct_child_reap(self):
        binding = self.begin()
        self.now[0] = 73 * S
        self.parent_control.incoming.extend(literal_result(binding))
        self.owner._groups = lambda _: (SimpleNamespace(pid=42002),)
        with self.assertRaisesRegex(control.ProducerError, "group/session"):
            self.owner.finish()
        self.assertFalse(self.owner.closed)
        with self.assertRaisesRegex(control.ProducerError, "owner retained"):
            self.owner.close()
        self.assertEqual(self.process.signals, [])

    def test_source_drift_before_spawn_cannot_handoff_or_start_child(self):
        (self.repo / "source.cpp").write_bytes(b"drift")
        with self.assertRaisesRegex(control.ProducerError, "input hash"):
            self.owner.start(self.cohort, 101)
        self.assertIsNone(self.owner.process)
        self.assertFalse(self.peer.handed_off)
        self.owner.close()

    def test_large_private_log_is_observed_without_reading_child_output(self):
        self.owner.start(self.cohort, 101)
        os.ftruncate(self.owner.log_fd, 4 * 1024 * 1024 + 1)
        with self.assertRaisesRegex(control.ProducerError, "log identity or size"):
            self.owner.send_go(literal_normal(self.lobby), self.lobby, self.room)
        self.assertFalse(self.owner.go_attempted)

    def test_control_close_failure_still_attempts_verified_child_cleanup(self):
        self.owner.start(self.cohort, 101)
        self.parent_control.close_error = True
        with self.assertRaisesRegex(control.ProducerError, "control close incomplete"):
            self.owner.close()
        self.assertEqual(self.process.signals, [signal.SIGTERM])
        self.assertTrue(self.owner.reaped)
        self.assertFalse(self.owner.closed)
        self.parent_control.close_error = False
        self.owner.close()
        self.assertTrue(self.owner.closed)


    def test_takeover_boot_mismatch_never_retires_parent(self):
        self.parent_control.incoming[40] ^= 1
        with self.assertRaises(control.ProducerError):
            self.owner.start(self.cohort, 101)
        self.assertFalse(self.owner.parent_retired)
        self.assertFalse(self.tcp.closed)

    def test_takeover_endpoint_mismatch_never_retires_parent(self):
        self.parent_control.incoming[65] ^= 1
        with self.assertRaises(control.ProducerError):
            self.owner.start(self.cohort, 101)
        self.assertFalse(self.owner.parent_retired)
        self.assertFalse(self.tcp.closed)

    def test_artifact_drift_is_rejected_before_any_child_or_handoff(self):
        self.elf.write_bytes(b"\x7fELFchanged")
        with self.assertRaisesRegex(control.ProducerError, "input hash"):
            self.owner.start(self.cohort, 101)
        self.assertIsNone(self.owner.process)
        self.assertFalse(self.peer.handed_off)

    def test_one_failed_popen_retains_known_fds_without_retry_or_parent_close(self):
        attempts = []
        def failed(*args, **settings):
            attempts.append(args)
            self.assertIs(self.owner.control, self.parent_control)
            self.assertIs(self.owner.child_control, self.child_control)
            self.assertIsNotNone(self.owner.log_fd)
            raise OSError("injected Popen failure")
        self.owner._popen = failed
        with self.assertRaises(OSError):
            self.owner.start(self.cohort, 101)
        self.assertEqual(len(attempts), 1)
        self.assertTrue(self.peer.handed_off)
        self.assertFalse(self.tcp.closed)
        self.owner.close()
        self.assertTrue(self.owner.closed)
        self.assertTrue(self.parent_control.closed and self.child_control.closed)
        self.assertFalse(self.tcp.closed)

    def test_result_partial_reads_keep_original_absolute_guard(self):
        self.owner.deadline = 103 * S
        binding = self.begin()
        self.parent_control.incoming.extend(literal_result(binding))
        self.parent_control.on_recv = lambda: self.now.__setitem__(0, self.now[0] + S)
        with self.assertRaisesRegex(control.ProducerError, "absolute fixture deadline"):
            self.owner.finish()
        self.assertTrue(self.parent_control.incoming)
        self.assertFalse(self.owner.closed)
        self.assertFalse(self.owner.reaped)

    def test_full_hashes_are_prestart_and_postreap_not_control_polling(self):
        binding = self.begin()
        self.now[0] = 73 * S
        self.parent_control.incoming.extend(literal_result(binding))
        digest = control.file_digest
        phases = []
        def checked(path, maximum):
            phases.append(self.process.returncode)
            self.assertIsNotNone(self.process.returncode)
            return digest(path, maximum)
        with patch.object(control, "file_digest", side_effect=checked):
            self.owner._watch()
            self.assertEqual(phases, [])
            self.owner.finish()
        self.assertEqual(len(phases), 2)

    def test_child_environment_never_inherits_credentials_or_clock_injection(self):
        with patch.dict(os.environ, {"ARENA_JWT_KEY": "private-secret", "LD_PRELOAD": "/unused",
                                     "LD_AUDIT": "/unused", "PYTHONPATH": "/unused"}):
            self.owner.start(self.cohort, 101)
        self.assertTrue(self.owner.parent_retired)


    def test_result_cannot_claim_a_future_written_boundary(self):
        binding = self.begin()
        self.parent_control.incoming.extend(literal_result(binding))
        with self.assertRaisesRegex(control.ProducerError, "future transport evidence"):
            self.owner.finish()
        self.assertFalse(self.owner.reaped)


    def test_go_requires_actual_normal_armed_and_all_1000_warm_rooms(self):
        self.owner.start(self.cohort, 101)
        original = literal_normal(self.lobby)
        for flags, warm_rooms in ((3, 1000), (7, 0), (7, 999)):
            wrong = bytearray(original)
            struct.pack_into("!I", wrong, 96, flags)
            struct.pack_into("!Q", wrong, 128, warm_rooms)
            with self.subTest(flags=flags, warm=warm_rooms), self.assertRaises(control.ProducerError):
                self.owner.send_go(bytes(wrong), self.lobby, self.room)
        self.assertFalse(self.owner.go_attempted)
        self.assertEqual(self.parent_control.written, b"")
        # cohortComplete bit32 is absent until all1.2M final ACKs; not a GO condition.
        self.owner.send_go(original, self.lobby, self.room)
        self.assertTrue(self.owner.go_attempted)

    def test_go_rejects_normal_collector_lifecycle_and_observer_errors(self):
        self.owner.start(self.cohort, 101)
        for offset in (136, 144, 152):
            wrong = bytearray(literal_normal(self.lobby))
            struct.pack_into("!Q", wrong, offset, 1)
            with self.subTest(offset=offset), self.assertRaises(control.ProducerError):
                self.owner.send_go(bytes(wrong), self.lobby, self.room)
        self.assertFalse(self.owner.go_attempted)
        self.assertEqual(self.parent_control.written, b"")

    def test_go_late_status_validation_cannot_send_after_original_t0(self):
        self.owner.start(self.cohort, 101)
        inspect = self.owner._inspect
        def late(pid):
            if pid == self.lobby.pid:
                self.now[0] = 12 * S
            return inspect(pid)
        self.owner._inspect = late
        with self.assertRaisesRegex(control.ProducerError, "late or rebased"):
            self.owner.send_go(literal_normal(self.lobby), self.lobby, self.room)
        self.assertFalse(self.owner.go_attempted)
        self.assertEqual(self.parent_control.written, b"")

    def log_close_reuse(self, error):
        self.owner.start(self.cohort, 101)
        owned = self.owner.log_fd
        close = os.close
        calls, reused = [], []
        def release_then_error(descriptor):
            calls.append(descriptor)
            self.assertIsNone(self.owner.log_fd)
            close(descriptor)
            replacement = os.open(self.private / "logs/reused", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            reused.append(replacement)
            self.assertEqual(replacement, owned)
            raise OSError(error, "injected Linux close result")
        try:
            with patch.object(control.os, "close", side_effect=release_then_error):
                with self.assertRaisesRegex(control.ProducerError, "log close incomplete"):
                    self.owner.close()
                self.assertIsNone(self.owner.log_fd)
                self.assertTrue(self.owner.log_close_failed)
                self.assertFalse(self.owner.closed)
                with self.assertRaisesRegex(control.ProducerError, "previously failed"):
                    self.owner.close()
                self.assertEqual(calls, [owned])
                self.assertEqual(os.fstat(reused[0]).st_mode & 0o7777, 0o600)
        finally:
            for descriptor in reused:
                close(descriptor)

    def test_log_close_eio_released_reused_fd_is_never_retried(self):
        self.log_close_reuse(errno.EIO)

    def test_log_close_eintr_released_reused_fd_is_never_retried(self):
        self.log_close_reuse(errno.EINTR)


if __name__ == "__main__":
    unittest.main()
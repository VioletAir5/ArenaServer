"""Pure fixed-format/controller ownership tests. No process, socket, signal or PG."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import os
import socket
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zlib

import PublicFairnessController as controller
from PublicProcessFixture import FixtureConfig
from PublicProducerControl import ProducerConfig

S = 1_000_000_000
NONCE, SOURCE = b"\x11" * 16, b"\x22" * 32
BINDING = controller.Binding(NONCE, SOURCE, 91, 1001)


def put(raw, offset, value, width=8):
    raw[offset:offset + width] = value.to_bytes(width, "big")


def literal_header(raw, magic, opcode, hot=False):
    raw[:8] = magic
    put(raw, 8, 1, 2)
    raw[10] = opcode
    raw[16:32], raw[32:64] = NONCE, SOURCE
    put(raw, 64, 91)
    put(raw, 72, 1001)
    struct.pack_into("!IIQ", raw, 80, *((6000000, 100000, 10000)
                                     if hot else (1000, 1200, 50000000)))


def literal_normal_fields(raw, flags, complete=False, origin_ns=2*S):
    put(raw, 96, flags, 4)
    struct.pack_into("!7Q", raw, 104, 1200000, 1200000 if complete else 0,
                     0 if complete else 1200000, 1000, 0, 0, 0)
    struct.pack_into("!4Q", raw, 160, origin_ns, origin_ns+10*S,
                     origin_ns+70*S, origin_ns+100*S)


def normal_status(opcode=1, flags=7, complete=False, origin_ns=2*S):
    raw = bytearray(208)
    literal_header(raw, b"NACKCTL1", opcode)
    literal_normal_fields(raw, flags, complete, origin_ns)
    return bytes(raw)


def seal(raw, offset, ending):
    raw[offset:offset + 8] = ending
    put(raw, offset + 8, len(raw))
    put(raw, offset + 16, zlib.crc32(raw[:offset]), 4)
    return bytes(raw)


def normal_artifact(origin_ns=2*S):
    raw = bytearray(215536)
    literal_header(raw, b"NACKRPT1", 0)
    literal_normal_fields(raw, 127, True, origin_ns)
    raw[192] = 1
    put(raw, 200, 100000)
    struct.pack_into("!QQ4I4Q", raw, 208, 1001, 7, 1000, 64, 18750, 116,
                     215536, 10*S, 60*S, 30*S)
    for i in range(1000):
        at = 512 + i*64
        struct.pack_into("!7Q", raw, at, i+1, 7, origin_ns, 1400, 201, 1400, i*1200)
        raw[at+56] = 1
    raw[64512:214512] = b"\xff" * 150000
    put(raw, 214512, 1200000)
    struct.pack_into("!8Q", raw, 215440, 1200000, 1200000, 0, 0, 0, 0, 0, 0)
    return seal(raw, 215504, b"NACKEND1")


def hot_status(final=False, origin_ns=2*S):
    raw = bytearray(640)
    literal_header(raw, b"HOTOSTA1", 1, True)
    put(raw, 96, 255 if final else 99, 4)
    struct.pack_into("!2Q", raw, 104, origin_ns+10*S, origin_ns+70*S)
    if not final:
        put(raw,344,6000000)
        return bytes(raw)
    # Independent literal scalar positions; names from production never build these bytes.
    for offset, value in {120:6000000, 128:6000000, 136:1, 144:5999999,
                          152:6000000, 184:1, 232:1, 360:origin_ns+70*S-1,
                          376:5999999}.items():
        put(raw, offset, value)
    if final:
        put(raw, 600, 128)
        put(raw, 608, (1<<64)-1)
        put(raw, 616, (1<<64)-1)
    return bytes(raw)


def hot_artifact(origin_ns=2*S):
    raw = bytearray(802128)
    raw[:640] = hot_status(True, origin_ns)
    raw[:8], raw[10] = b"HOTOART1", 0
    struct.pack_into("!6Q", raw, 640, 1001, 7, 2001, 201, 4001, 5001)
    put(raw, 688, 32, 2)
    raw[696:728] = b"0123456789abcdef0123456789abcdef"
    struct.pack_into("!6I3QI", raw, 824, 750000, 6000, 128, 24, 1024, 32,
                     802128, 60*S, 30*S, 2048)
    struct.pack_into("!2I5Q", raw, 880, 48, 15, 1024, 751024, 775024, 799024, 802096)
    raw[1024:751024] = b"\xff" * 750000
    for i in range(6000):
        put(raw, 751024+i*4, 1000, 4)
    put(raw, 775024, 1, 4)
    for i in range(128):
        sequence = i+1 if i < 64 else 5999937+i-64
        due = origin_ns+10*S+(sequence-1)*10000
        struct.pack_into("!3q", raw, 799024+i*24, due, due+2, due+3)
    return seal(raw, 802096, b"HOTOEND1")


def public_result(origin_ns=2*S):
    samples = tuple((i+1 if i < 64 else 5999937+i-64,
                     origin_ns+10*S+((i+1 if i < 64 else 5999937+i-64)-1)*10000,
                     origin_ns+10*S+((i+1 if i < 64 else 5999937+i-64)-1)*10000+1,
                     origin_ns+10*S+((i+1 if i < 64 else 5999937+i-64)-1)*10000+4)
                    for i in range(128))
    return SimpleNamespace(transport_complete=True,
                           counts=dict(generated=6000000, enqueued=6000000,
                                       written=6000000, replies=6000000, unresolved_at_close=0),
                           public_errors=(0, 5999999, 0, 0, 0, 0, 0, 0, 0),
                           input_results=(0, 1, 0, 0, 0, 0, 0, 0), samples=samples)


class GuardedCase(unittest.TestCase):
    def setUp(self):
        for module, name in ((subprocess, "Popen"), (subprocess, "run"),
                             (socket, "socket"), (socket, "socketpair"),
                             (socket, "create_connection"), (os, "kill"), (os, "killpg")):
            guard = patch.object(module, name, side_effect=AssertionError("real resource denied"))
            guard.start()
            self.addCleanup(guard.stop)
        self.temp = tempfile.TemporaryDirectory(prefix="d35-controller-pure-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)/"fixture"
        ports = dict(gateway=31001, lobby=31002)
        observation = dict(ARENA_NORMAL_ACK_CAPTURE="1", ARENA_NORMAL_ACK_OPERATIONS_PORT="31003",
                           ARENA_NORMAL_ACK_REPORT_DIR=str(root/"observations"),
                           ARENA_NORMAL_ACK_RUN_NONCE=NONCE.hex(), ARENA_NORMAL_ACK_SOURCE_PIN=SOURCE.hex())
        f = FixtureConfig(controller.ROOT, Path("/build"), Path("/python"), Path("/pg"),
                          root, "1"*40, {"source.py":"a"*64}, {"ArenaLobby":"b"*64}, ports,
                          capacity_environment={"ARENA_BATTLE_TICKS":"100000"},
                          max_run_seconds=300, observation_environment=observation)
        p = ProducerConfig(Path("/producer"), controller.ROOT, root, "c"*64,
                           {"source.py":"a"*64}, NONCE, SOURCE)
        self.spec = controller.RunSpec(f, p, 31003)

class CodecTest(GuardedCase):
    def values(self):
        n = controller.decode_normal_artifact(normal_artifact(), BINDING)
        h = controller.decode_hot_artifact(hot_artifact(), BINDING)
        return n, h

    def test_literal_arm_and_closed_hot_header_match_every_offset(self):
        identities = tuple((i+1, 7) for i in range(1000))
        actual = controller.command(BINDING, 1, identities, (1001, 7))
        expected = bytearray(16112)
        literal_header(expected, b"NACKCTL1", 1)
        for i in range(1001):
            struct.pack_into("!QQ", expected, 96+i*16, i+1, 7)
        self.assertEqual(actual, bytes(expected))
        hot = bytearray(96)
        literal_header(hot, b"HOTOCTL1", 1, True)
        self.assertEqual(controller.command(BINDING, 1, hot=True), bytes(hot))
        with self.assertRaises(controller.ControllerError):
            controller.command(BINDING, 1)
        with self.assertRaises(controller.ControllerError):
            controller.command(BINDING, 1, identities[:-1], (1001, 7))

    def test_literal_final_reports_pass_original_gates_without_heap_claim(self):
        n, h = self.values()
        identities = tuple((i+1, 7) for i in range(1000))
        self.assertEqual(controller.normal_gate(n, identities, (1001, 7)), 100000)
        member = SimpleNamespace(player=2001, epoch=4001)
        self.assertTrue(controller.hot_gate(h, public_result(), (1001, 7), member, n.status))
        self.assertTrue(n.bitmap.readonly and h.bitmap.readonly)

    def test_crc_and_reserved_mutations_fail_even_with_resealed_crc(self):
        for factory, decoder, footer, ending, offsets in (
            (normal_artifact, controller.decode_normal_artifact, 215504, b"NACKEND1",
             (11,100,193,272,569,215524)),
            (hot_artifact, controller.decode_hot_artifact, 802096, b"HOTOEND1",
             (11,100,624,690,728,876,928,802116))):
            for offset in offsets:
                raw = bytearray(factory())
                raw[offset] ^= 1
                with self.subTest(offset=offset):
                    with self.assertRaises(controller.ControllerError):
                        decoder(bytes(raw), BINDING)
                    # Footer reserved mutations remain invalid; body reserved errors survive a valid CRC.
                    with self.assertRaises(controller.ControllerError):
                        decoder(seal(raw, footer, ending), BINDING)

    def test_source_nonce_birth_dimensions_and_exact_sizes_are_binding(self):
        for factory, decoder, footer, ending in (
            (normal_artifact, controller.decode_normal_artifact, 215504, b"NACKEND1"),
            (hot_artifact, controller.decode_hot_artifact, 802096, b"HOTOEND1")):
            original = factory()
            for offset in (0,8,10,16,32,64,72,80,84,88):
                raw = bytearray(original)
                raw[offset] ^= 1
                with self.subTest(offset=offset), self.assertRaises(controller.ControllerError):
                    decoder(seal(raw, footer, ending), BINDING)
            for raw in (original[:-1], original+b"x"):
                with self.assertRaises(controller.ControllerError):
                    decoder(raw, BINDING)

    def test_original_first_due_offset_holes_and_p99_cannot_be_replaced(self):
        identities = tuple((i+1, 7) for i in range(1000))
        for offset, value in ((512+16,12*S+1),(512+32,202),(512+48,1),(64512,0)):
            raw = bytearray(normal_artifact())
            put(raw, offset, value, 1 if offset == 64512 else 8)
            n = controller.decode_normal_artifact(seal(raw,215504,b"NACKEND1"),BINDING)
            self.assertIsNone(controller.normal_gate(n,identities,(1001,7)))
        raw = bytearray(normal_artifact())
        put(raw,200,10000001)
        n = controller.decode_normal_artifact(seal(raw,215504,b"NACKEND1"),BINDING)
        self.assertIsNone(controller.normal_gate(n,identities,(1001,7)))

    def test_incomplete_normal_diagnostic_has_no_percentile_or_success(self):
        raw = bytearray(normal_artifact())
        raw[192] = 0
        put(raw,200,0)
        put(raw,112,1199999)
        put(raw,120,1)
        n = controller.decode_normal_artifact(seal(raw,215504,b"NACKEND1"),BINDING)
        self.assertIsNone(n.status.p99)
        self.assertIsNone(controller.normal_gate(n,tuple((i+1,7) for i in range(1000)),(1001,7)))

    def test_hot_known_api_rejection_and_bin_boundary_unknown_are_permitted(self):
        n, h = self.values()
        self.assertTrue(controller.hot_conservation(h))
        raw = bytearray(hot_artifact())
        put(raw,176,1)  # Original binBoundaryUnknown is allowed, window unknown is not.
        put(raw,751024,999,4)
        changed = controller.decode_hot_artifact(seal(raw,802096,b"HOTOEND1"),BINDING)
        self.assertTrue(controller.hot_gate(changed,public_result(),(1001,7),
                                           SimpleNamespace(player=2001,epoch=4001),n.status))

    def test_public_transport_complete_never_substitutes_for_actual_ah_offers(self):
        n, _ = self.values()
        for offset, value in ((120,5999999),(184,0),(232,0),(504,1),(512,1),(448,1)):
            raw = bytearray(hot_artifact())
            put(raw,offset,value)
            h = controller.decode_hot_artifact(seal(raw,802096,b"HOTOEND1"),BINDING)
            self.assertFalse(controller.hot_gate(h,public_result(),(1001,7),
                                                SimpleNamespace(player=2001,epoch=4001),n.status))

    def test_original_last_ten_microseconds_trace_join_is_not_send_return_order(self):
        n, h = self.values()
        self.assertTrue(controller.hot_gate(h,public_result(),(1001,7),
                                           SimpleNamespace(player=2001,epoch=4001),n.status))
        raw = bytearray(hot_artifact())
        put(raw,802088,72*S)
        late = controller.decode_hot_artifact(seal(raw,802096,b"HOTOEND1"),BINDING)
        self.assertFalse(controller.hot_gate(late,public_result(),(1001,7),
                                            SimpleNamespace(player=2001,epoch=4001),n.status))
        raw = bytearray(hot_artifact())
        put(raw,608,0)
        with self.assertRaises(controller.ControllerError):
            controller.decode_hot_artifact(seal(raw,802096,b"HOTOEND1"),BINDING)

    def test_fixed_profile_rejects_default_battle_duration_and_wrong_guard(self):
        with self.assertRaises(controller.ControllerError):
            controller.RunSpec(replace(self.spec.fixture,max_run_seconds=240),self.spec.producer,31003)
        with self.assertRaises(controller.ControllerError):
            controller.RunSpec(replace(self.spec.fixture,capacity_environment={"ARENA_BATTLE_TICKS":"100"}),
                               self.spec.producer,31003)


    def test_legitimate_prebegin_status_and_original_live_clock_are_distinct(self):
        raw = bytearray(208)
        literal_header(raw,b"NACKCTL1",2)
        put(raw,96,1,4)
        struct.pack_into("!3Q",raw,104,1200000,0,1200000)
        status = controller.decode_normal_status(bytes(raw),BINDING)
        self.assertEqual((status.warm,status.start,status.end,status.tail),(0,0,0,0))
        put(raw,168,1)
        with self.assertRaises(controller.ControllerError):
            controller.decode_normal_status(bytes(raw),BINDING)

    def test_private_artifact_reader_rejects_mode_and_symlink_before_use(self):
        directory = self.spec.fixture.root
        directory.mkdir(mode=0o700)
        path = directory/"report.bin"
        fd = os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        raw = normal_artifact()
        try:
            os.write(fd,raw)
        finally:
            os.close(fd)
        self.assertEqual(controller.read_artifact(directory,"report.bin",215536),raw)
        path.chmod(0o644)
        with self.assertRaises(controller.ControllerError):
            controller.read_artifact(directory,"report.bin",215536)
        path.chmod(0o600)
        (directory/"alias.bin").symlink_to(path)
        with self.assertRaises((OSError,controller.ControllerError)):
            controller.read_artifact(directory,"alias.bin",215536)


class Harness:
    """Fake owners exercise the full real orchestration path, not a second run implementation."""
    def __init__(self, test):
        self.test, self.events, self.clock = test, [], 2*S
        self.unknown = self.monitor_bad = self.monitor_invalid = self.late = self.retime = self.warm_poll = False
        self.fixture = self.cohort = self.producer = None
        self.arm_count = self.go_count = self.read_count = 0
        self.expected_login_workers = 3
        self.cohort_arguments = None
        self.original_ns = self.arm_origin_ns = self.clock
        self.cohort_elapsed_ns = self.takeover_elapsed_ns = 0
        self.fixture_close_ns = None
        self.whole_deadline = self.original_ns + test.spec.fixture.max_run_seconds*S
        self.arm_windows, self.go_windows = [], []

    def sleep(self, seconds):
        self.clock += max(1, int(seconds*S))

    def fixture_factory(self, config):
        h = self
        class Fixture:
            def __init__(self):
                self.seed, self.nonce = object(), "seed-owner-nonce"
                self.roles = {role:SimpleNamespace(pid=91+i,birth=1001+i)
                              for i,role in enumerate(("lobby","storage","auth","room-a","room-b","gateway"))}
                self.tokens = {"ARENA_OPERATIONS_TOKEN":"private-unit-credential"}
                self.root_owned = self.closed = False
            def prepare(self):
                h.events.append("prepare")
                config.root.mkdir(mode=0o700)
                (config.root/"observations").mkdir(mode=0o700)
                self.root_owned = True
            def start(self):
                h.events.append("stack-start")
            def snapshot(self):
                h.events.append("snapshot")
            def close(self):
                h.events.append("fixture-close")
                self.closed = True
                if h.fixture_close_ns is not None:
                    h.clock = h.fixture_close_ns
        h.fixture = Fixture()
        return h.fixture

    def cohort_factory(self, seed, port, *, workers, playing_workers, match_join_slots,
                       deadline_monotonic):
        self.test.assertEqual(workers, self.expected_login_workers)
        self.test.assertEqual((playing_workers, match_join_slots),
                              (self.test.spec.playing_workers, 2))
        self.cohort_arguments = (workers, playing_workers, match_join_slots, deadline_monotonic)
        setup = self.test.spec.measurement_setup_seconds
        expected_guard = self.test.spec.fixture.max_run_seconds if setup is None else setup
        self.test.assertEqual(deadline_monotonic, self.original_ns/S + expected_guard)
        h = self
        class Cohort:
            def __init__(self):
                self.closed = False
                self.players = {i:SimpleNamespace(player=i,session=i+1000,epoch=i+2000)
                                for i in range(1,2003)}
            def start(self):
                h.events.append("cohort-start")
                h.clock += h.cohort_elapsed_ns
                result = []
                for i in range(1,1002):
                    members = (2*i-1,2*i)
                    result.append(SimpleNamespace(room=i,incarnation=7,members=members,
                        snapshot={"players":{p:{"session":p+1000,"epoch":p+3000}
                                             for p in members}}))
                return result
            def close(self):
                h.events.append("cohort-close")
                self.closed = True
        h.cohort = Cohort()
        return h.cohort

    def producer_factory(self, config, deadline):
        h = self
        expected = h.whole_deadline
        if h.test.spec.measurement_setup_seconds is not None:
            expected = min(expected, h.clock+300*S)
        h.test.assertEqual(deadline, expected)
        h.producer_deadline = deadline
        class Producer:
            closed = False
            evidence = {"pid":79,"identity_status":"unit-owner"}
            def start(self, cohort, player):
                h.test.assertIs(self,h.producer)
                h.events.append("takeover")
                h.clock += h.takeover_elapsed_ns
                h.test.assertEqual(player,2001)
            def send_go(self, raw, lobby, hot):
                h.events.append("go")
                h.go_count += 1
                h.test.assertEqual(raw[10],2 if h.warm_poll else 1)
                h.test.assertEqual(int.from_bytes(raw[96:100],"big")&7,7)
                h.go_windows.append(struct.unpack_from("!4Q", raw, 160))
            def finish(self):
                h.events.append("finish")
                if h.unknown:
                    raise controller.ControllerError("fake unknown producer")
                h.clock = h.arm_origin_ns+71*S
                self.closed = True
                return public_result(h.arm_origin_ns)
            def close(self):
                h.events.append("producer-close")
                if h.unknown:
                    raise controller.ControllerError("fake birth is unknown")
                self.closed = True
        h.producer = Producer()
        return h.producer

    def operations_factory(self, spec, fixture, binding, deadline, **kwargs):
        h = self
        h.test.assertIs(fixture,h.fixture)
        h.test.assertEqual(binding,BINDING)
        h.test.assertEqual(deadline,h.whole_deadline)
        class Ops:
            def call(self, method, payload, boundary):
                h.test.assertLessEqual(boundary,h.whole_deadline)
                if method.endswith(".arm"):
                    h.events.append("arm")
                    h.arm_count += 1
                    h.arm_origin_ns = h.clock
                    h.test.assertEqual(len(payload),16112)
                    if h.late:
                        h.clock = h.arm_origin_ns+10*S
                    raw = normal_status(flags=3 if h.late or h.retime or h.warm_poll else 7,
                                        origin_ns=h.arm_origin_ns)
                    h.arm_windows.append(struct.unpack_from("!4Q", raw, 160))
                    return raw
                if method == "lobby.normal_ack.status":
                    raw = bytearray(normal_status(2, origin_ns=h.arm_origin_ns))
                    if h.retime:
                        for at in (160,168,176,184):
                            put(raw,at,int.from_bytes(raw[at:at+8],"big")+1)
                    return bytes(raw)
                if method == "lobby.hot_offer.status":
                    return hot_status(origin_ns=h.arm_origin_ns)
                h.test.assertEqual(method,"lobby.normal_ack.stop")
                h.events.append("normal-stop")
                h.test.assertGreaterEqual(h.clock,h.arm_origin_ns+100*S)
                return normal_status(3,47,True,h.arm_origin_ns)
            def close(self):
                h.events.append("control-close")
        return Ops()

    def monitor_factory(self, fixture, deadline, **kwargs):
        h = self
        h.test.assertEqual(deadline,h.whole_deadline)
        class Monitor:
            peaks, samples = {"lobby":4096}, 1
            closed = False
            def start(self):
                h.events.append("monitor-start")
            def close(self):
                h.events.append("monitor-close")
                if h.monitor_bad:
                    raise controller.ControllerError("fake monitor live")
                self.closed = True
                if h.monitor_invalid:
                    raise controller.ControllerError("fake invalid sample after actual join")
        return Monitor()

    def reader(self, directory, filename, size):
        self.test.assertTrue(self.fixture.closed and self.producer.closed)
        self.read_count += 1
        self.events.append("artifact")
        raw = (normal_artifact(self.arm_origin_ns) if filename.startswith("normal-ack-")
               else hot_artifact(self.arm_origin_ns))
        self.test.assertEqual(len(raw),size)
        return raw

    def run(self):
        return controller.run(self.test.spec,fixture_factory=self.fixture_factory,
            cohort_factory=self.cohort_factory,producer_factory=self.producer_factory,
            operations_factory=self.operations_factory,monitor_factory=self.monitor_factory,
            reader=self.reader,admission_reader=lambda _:{"active":0,"peak":2002,"rejected":0},
            now_ns=lambda:self.clock,sleep=self.sleep)


class BoundedSetupTest(GuardedCase):
    def bounded(self, seconds=350):
        self.spec = replace(self.spec,
                            fixture=replace(self.spec.fixture, max_run_seconds=seconds+100),
                            playing_workers=16, measurement_setup_seconds=seconds)
        return Harness(self)

    def saved(self):
        import json
        return json.loads((self.spec.fixture.root/"public-fairness-result.json").read_text())

    def test_original_profile_keeps_300s_guard_and_evidence(self):
        h = Harness(self)
        result = h.run()
        self.assertIsNone(self.spec.measurement_setup_seconds)
        self.assertEqual((self.spec.setup_guard_seconds, self.spec.whole_guard_seconds), (200, 300))
        self.assertEqual((result["setup_profile"], result["setup_guard_seconds"],
                          result["whole_guard_seconds"]), ("original-300s", 200, 300))
        self.assertEqual(h.cohort_arguments, (3, 32, 2, 302))
        self.assertEqual(h.arm_windows, [(2*S, 12*S, 72*S, 102*S)])
        self.assertEqual(h.go_windows, h.arm_windows)
        self.assertEqual((h.arm_count, h.go_count, h.read_count), (1, 1, 2))
        self.assertTrue(result["original_load_gates"])

    def test_bounded_profile_configuration_is_exact_and_finite(self):
        for seconds in (201, 350, 500):
            with self.subTest(seconds=seconds):
                spec = replace(self.spec,
                               fixture=replace(self.spec.fixture, max_run_seconds=seconds+100),
                               playing_workers=16, measurement_setup_seconds=seconds)
                self.assertEqual((spec.setup_guard_seconds, spec.whole_guard_seconds),
                                 (seconds, seconds+100))
                self.assertEqual(spec.fixture.max_run_seconds, seconds+100)
        for seconds in (0, -1, 200, 501, True, False, 350.0, "350"):
            with self.subTest(invalid=seconds), self.assertRaises(controller.ControllerError):
                replace(self.spec, measurement_setup_seconds=seconds)
        for seconds, whole in ((201, 300), (350, 300), (350, 451), (500, 599), (None, 600)):
            with self.subTest(setup=seconds, whole=whole), self.assertRaises(controller.ControllerError):
                replace(self.spec, fixture=replace(self.spec.fixture, max_run_seconds=whole),
                        measurement_setup_seconds=seconds)
        self.assertFalse(self.spec.fixture.root.exists())

    def test_early_bounded_setup_preserves_the_producer_guard(self):
        h = self.bounded()
        result = h.run()
        self.assertEqual(h.producer_deadline, h.original_ns+300*S)
        self.assertEqual(h.arm_windows, [(2*S, 12*S, 72*S, 102*S)])
        self.assertTrue(result["original_load_gates"])

    def test_public_measurement_can_read_a_large_gateway_log(self):
        logs = Path(self.temp.name)
        path = logs/"gateway-private-0.log"
        line = b"year event=request_end msg_id=56 code=0\n"
        with path.open("wb") as stream:
            for _ in range(160):
                stream.write(line*1024)
            stream.write(b"connection_admission active=0 peak=2002 rejected=0 "
                         b"global=0 per_ip=0 local=0 not_ready=0\n")
        fixture = SimpleNamespace(logs=logs, config=self.spec.fixture)
        self.assertGreater(path.stat().st_size, fixture.config.log_file_limit_bytes)
        with self.assertRaisesRegex(controller.ControllerError, "exceeds its read bound"):
            controller.gateway_admission(fixture)
        fixture.config = replace(fixture.config, public_measurement_logs=True)
        self.assertEqual(controller.gateway_admission(fixture)["peak"], 2002)
        self.assertEqual(fixture.config.log_total_limit_bytes, 4*1024**3)

    def test_late_253s_setup_arms_once_without_retiming_load_window(self):
        h = self.bounded()
        h.cohort_elapsed_ns = 253*S
        h.warm_poll = True
        result = h.run()
        self.assertEqual(h.cohort_arguments, (3, 16, 2, 352))
        self.assertEqual(h.whole_deadline, 452*S)
        self.assertEqual((result["setup_profile"], result["setup_guard_seconds"],
                          result["whole_guard_seconds"]), ("bounded-setup", 350, 450))
        for name in ("cohort_elapsed_ns", "takeover_elapsed_ns", "pre_arm_elapsed_ns"):
            self.assertEqual(result[name], 253*S)
        self.assertEqual(h.arm_windows, [(255*S, 265*S, 325*S, 355*S)])
        self.assertEqual(h.go_windows, h.arm_windows)
        self.assertEqual((h.arm_count, h.go_count, h.read_count), (1, 1, 2))
        self.assertTrue(result["original_load_gates"])
        self.assertTrue(result["original_hot_gate"])
        self.assertEqual(result["normal_seen"], 1_200_000)
        self.assertEqual(result["normal_p99_upper_nanos"], 100_000)
        self.assertFalse(result["full_day35_acceptance"])
        self.assertFalse(result["observer_heap_qualified"])
        self.assertTrue(result["physically_closed"])

    def test_original_profile_refuses_late_253s_setup_before_arm(self):
        h = Harness(self)
        h.cohort_elapsed_ns = 253*S
        with self.assertRaises(controller.ControllerError):
            h.run()
        self.assertEqual(h.cohort_arguments, (3, 32, 2, 302))
        self.assertEqual((h.arm_count, h.go_count, h.read_count), (0, 0, 0))
        self.assertTrue(h.fixture.closed and h.cohort.closed and h.producer.closed)
        result = self.saved()
        self.assertEqual(result["setup_profile"], "original-300s")
        self.assertEqual(result["pre_arm_elapsed_ns"], 253*S)
        self.assertEqual(result["whole_guard_seconds"], 300)
        self.assertFalse(result["original_load_gates"])

    def test_bounded_setup_expiry_before_takeover_cannot_arm(self):
        h = self.bounded()
        h.cohort_elapsed_ns = 350*S+1
        with self.assertRaises(controller.ControllerError):
            h.run()
        self.assertEqual((h.arm_count, h.go_count, h.read_count), (0, 0, 0))
        self.assertNotIn("takeover", h.events)
        self.assertIsNone(h.producer)
        self.assertTrue(h.fixture.closed and h.cohort.closed)
        self.assertEqual(self.saved()["cohort_elapsed_ns"], 350*S+1)

    def test_takeover_time_counts_against_same_setup_deadline(self):
        h = self.bounded()
        h.cohort_elapsed_ns = 349*S
        h.takeover_elapsed_ns = S+1
        with self.assertRaises(controller.ControllerError):
            h.run()
        self.assertEqual((h.arm_count, h.go_count, h.read_count), (0, 0, 0))
        result = self.saved()
        self.assertEqual(result["cohort_elapsed_ns"], 349*S)
        self.assertEqual(result["takeover_elapsed_ns"], 350*S+1)
        self.assertEqual(result["pre_arm_elapsed_ns"], 350*S+1)
        self.assertEqual(h.whole_deadline, 452*S)
        self.assertTrue(h.fixture.closed and h.cohort.closed and h.producer.closed)

    def test_exact_setup_boundary_never_extends_whole_guard(self):
        h = self.bounded()
        h.cohort_elapsed_ns = 350*S
        with self.assertRaises(controller.ControllerError):
            h.run()
        self.assertEqual((h.arm_count, h.go_count, h.read_count), (1, 1, 0))
        self.assertEqual(h.arm_windows, [(352*S, 362*S, 422*S, 452*S)])
        self.assertEqual(h.go_windows, h.arm_windows)
        self.assertGreaterEqual(h.clock, h.whole_deadline)
        self.assertTrue(h.fixture.closed and h.cohort.closed and h.producer.closed)

    def test_completed_measurement_must_close_before_whole_guard(self):
        h = self.bounded()
        h.cohort_elapsed_ns = 253*S
        h.fixture_close_ns = h.whole_deadline
        with self.assertRaises(controller.ControllerError):
            h.run()
        self.assertEqual((h.arm_count, h.go_count, h.read_count), (1, 1, 0))
        self.assertEqual(h.clock, 452*S)
        self.assertEqual(h.arm_windows, [(255*S, 265*S, 325*S, 355*S)])
        self.assertTrue(h.fixture.closed and h.cohort.closed and h.producer.closed)
        self.assertFalse(self.saved()["original_load_gates"])


class OwnershipTest(GuardedCase):
    def test_full_positive_fake_owner_path_is_once_only_and_postdrain(self):
        h = Harness(self)
        result = h.run()
        self.assertTrue(result["original_load_gates"])
        self.assertFalse(result["full_day35_acceptance"])
        self.assertFalse(result["observer_heap_qualified"])
        self.assertEqual((h.arm_count,h.go_count,h.read_count),(1,1,2))
        for before,after in (("takeover","arm"),("arm","go"),("finish","normal-stop"),
                             ("producer-close","cohort-close"),("cohort-close","fixture-close"),
                             ("fixture-close","artifact")):
            self.assertLess(h.events.index(before),h.events.index(after))
        private = self.spec.fixture.root/"public-fairness-result.json"
        self.assertEqual(private.stat().st_mode&0o7777,0o600)
        self.assertNotIn(b"private-unit-credential",private.read_bytes())

    def test_default_storage_four_reserves_health_without_changing_windows(self):
        h = Harness(self)
        self.assertEqual(self.spec.fixture.storage_workers, 4)
        result = h.run()
        self.assertEqual(h.cohort_arguments, (3, 32, 2, 302))
        self.assertTrue(result["original_load_gates"])
        self.assertEqual((h.arm_count, h.go_count), (1, 1))

    def test_explicit_storage_five_preserves_four_auth_login_slots(self):
        self.spec = controller.RunSpec(replace(self.spec.fixture, storage_workers=5),
                                       self.spec.producer, 31003)
        h = Harness(self)
        h.expected_login_workers = 4
        result = h.run()
        self.assertEqual(h.cohort_arguments, (4, 32, 2, 302))
        self.assertTrue(result["original_load_gates"])
        self.assertEqual((h.arm_count, h.go_count), (1, 1))

    def test_bounded_playing_workers_change_only_the_public_setup(self):
        self.spec = replace(self.spec, playing_workers=16)
        h = Harness(self)
        result = h.run()
        self.assertEqual(h.cohort_arguments, (3, 16, 2, 302))
        self.assertEqual(result["setup_playing_workers"], 16)
        self.assertTrue(result["original_load_gates"])
        self.assertEqual((h.arm_count, h.go_count), (1, 1))

    def test_playing_workers_rejects_out_of_range_and_nonintegers(self):
        for value in (0, 1, 33, 16.0, "16", True):
            with self.subTest(value=value), self.assertRaisesRegex(
                    controller.ControllerError, "invalid Playing setup workers"):
                replace(self.spec, playing_workers=value)

    def test_auth_capacity_still_limits_logins_with_a_larger_storage_pool(self):
        environment = dict(self.spec.fixture.capacity_environment, ARENA_AUTH_WORKERS="2")
        self.spec = controller.RunSpec(replace(self.spec.fixture, storage_workers=5,
                                              capacity_environment=environment),
                                       self.spec.producer, 31003)
        h = Harness(self)
        h.expected_login_workers = 2
        h.run()
        self.assertEqual(h.cohort_arguments, (2, 32, 2, 302))

    def test_single_storage_worker_profile_rejects_before_any_fixture_io(self):
        single = replace(self.spec.fixture, storage_workers=1)
        with self.assertRaisesRegex(controller.ControllerError, "reserved Storage worker"):
            controller.RunSpec(single, self.spec.producer, 31003)
        self.assertFalse(single.root.exists())

    def test_actual_armed_status_can_enable_go_without_cohort_complete(self):
        h = Harness(self)
        h.warm_poll = True
        result = h.run()
        self.assertTrue(result["original_load_gates"])
        self.assertEqual((h.arm_count,h.go_count),(1,1))

    def test_late_warmup_cannot_rearm_go_or_rebase_original_window(self):
        h = Harness(self)
        h.late = True
        with self.assertRaises(controller.ControllerError):
            h.run()
        self.assertEqual((h.arm_count,h.go_count),(1,0))
        self.assertTrue(h.fixture.closed)

    def test_retimed_status_is_rejected_before_any_go(self):
        h = Harness(self)
        h.retime = True
        with self.assertRaises(controller.ControllerError):
            h.run()
        self.assertEqual((h.arm_count,h.go_count),(1,0))
        self.assertTrue(h.fixture.closed)

    def test_unknown_producer_identity_blocks_cohort_fixture_and_pg_cleanup(self):
        h = Harness(self)
        h.unknown = True
        with self.assertRaises(controller.ControllerError):
            h.run()
        self.assertNotIn("cohort-close",h.events)
        self.assertNotIn("fixture-close",h.events)
        self.assertFalse(h.fixture.closed)
        self.assertEqual(h.read_count,0)
        import json
        saved = json.loads((self.spec.fixture.root/"public-fairness-result.json").read_text())
        self.assertEqual(saved["producer_evidence"]["pid"],79)

    def test_unjoined_monitor_cannot_race_fixture_cleanup(self):
        h = Harness(self)
        h.monitor_bad = True
        with self.assertRaises(controller.ControllerError):
            h.run()
        self.assertNotIn("fixture-close",h.events)
        self.assertNotIn("cohort-close",h.events)
        self.assertFalse(h.fixture.closed)


    def test_joined_invalid_monitor_still_allows_normal_stack_cleanup_and_fails_result(self):
        h = Harness(self)
        h.monitor_invalid = True
        with self.assertRaises(controller.ControllerError):
            h.run()
        self.assertIn("cohort-close",h.events)
        self.assertIn("fixture-close",h.events)
        self.assertTrue(h.fixture.closed)
        self.assertEqual(h.read_count,0)

    def test_monitor_records_physical_join_before_reporting_bad_samples(self):
        stopped = []
        monitor = object.__new__(controller.Monitor)
        monitor.stop_event = SimpleNamespace(set=lambda:stopped.append(True))
        monitor.thread = SimpleNamespace(ident=71,join=lambda timeout:None,is_alive=lambda:False)
        monitor.start_attempted,monitor.closed,monitor.failure = True,False,"invalid samples"
        with self.assertRaises(controller.ControllerError):
            monitor.close()
        self.assertTrue(monitor.closed)
        self.assertEqual(stopped,[True])

    def test_unknown_thread_start_cannot_claim_a_physical_join(self):
        stopped = []
        monitor = object.__new__(controller.Monitor)
        monitor.stop_event = SimpleNamespace(set=lambda:stopped.append(True))
        def failed():
            raise OSError("injected thread start outcome")
        monitor.thread = SimpleNamespace(ident=None,start=failed)
        monitor.start_attempted,monitor.closed,monitor.failure = False,False,None
        with self.assertRaises(OSError):
            monitor.start()
        with self.assertRaisesRegex(controller.ControllerError,"start outcome"):
            monitor.close()
        self.assertFalse(monitor.closed)
        self.assertEqual(stopped,[True])


class WirePeer:
    def __init__(self, raw, clock):
        self.raw, self.clock = bytearray(raw), clock
        self.sent = bytearray()
        self.closed = self.interrupted = False
        self.advance = False

    def settimeout(self, value):
        if self.advance:
            self.clock[0] += S//3
        if value <= 0:
            raise AssertionError("absolute timeout lost")

    def send(self, data):
        if not self.interrupted:
            self.interrupted = True
            raise InterruptedError()
        size = min(3,len(data))
        self.sent.extend(data[:size])
        return size

    def recv(self, size):
        size = min(size,3,len(self.raw))
        result = bytes(self.raw[:size])
        del self.raw[:size]
        return result

    def close(self):
        self.closed = True


class RpcTest(GuardedCase):
    def ops(self, *, size=5, extra=b"", bad=False):
        clock = [2*S]
        peer = WirePeer(struct.pack("!I",size)+b"reply"+extra,clock)
        class Request:
            def __init__(self,**kwargs):
                self.__dict__.update(kwargs)
            def SerializeToString(self):
                return b"rpc-request"
        class Response:
            @staticmethod
            def FromString(raw):
                if raw != b"reply":
                    raise ValueError("literal response differs")
                return SimpleNamespace(request_id=1,correlation_id="d35-control-1",
                    protocol_version=1,keep_alive=False,status=10 if bad else 0,payload=b"scalar")
        ops = object.__new__(controller.Operations)
        ops.protocol = SimpleNamespace(Request=Request,Response=Response)
        ops.port,ops.binding,ops.deadline = 31003,BINDING,302*S
        ops.token,ops.sequence,ops.peer = "private-unit-credential",0,None
        ops.now = lambda:clock[0]
        ops.connect = lambda *args,**kwargs:peer
        return ops,peer

    def test_partial_interrupted_private_exchange_has_one_fixed_frame_and_eof(self):
        ops,peer = self.ops()
        self.assertEqual(ops.call("lobby.normal_ack.status",b"header",12*S),b"scalar")
        self.assertEqual(ops.last_response_status, 0)
        self.assertEqual(bytes(peer.sent),struct.pack("!I",11)+b"rpc-request")
        self.assertTrue(peer.closed)
        self.assertIsNone(ops.peer)

    def test_oversized_extra_and_unauthenticated_private_replies_fail_closed(self):
        for kwargs in ({"size":17405},{"extra":b"x"},{"bad":True}):
            ops,peer = self.ops(**kwargs)
            with self.subTest(kwargs=kwargs),self.assertRaises(controller.ControllerError):
                ops.call("lobby.normal_ack.status",b"header",12*S)
            self.assertTrue(peer.closed)

    def test_partial_io_cannot_refresh_original_absolute_deadline(self):
        ops,peer = self.ops()
        peer.advance = True
        with self.assertRaises(controller.ControllerError):
            ops.call("lobby.normal_ack.status",b"header",12*S)
        self.assertTrue(peer.closed)
        self.assertGreater(len(peer.sent),0)
        self.assertLess(len(peer.sent),15)


if __name__ == "__main__":
    unittest.main()

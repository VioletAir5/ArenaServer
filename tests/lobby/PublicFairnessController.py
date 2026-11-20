"""Fixed public Day35 orchestration. Importing this module starts no resources.

NORMAL final durable ACKs, actual AH HOT offers and public transport evidence
remain separate. This controller cannot qualify the pending observer heap bound.
"""
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
import json
import os
import socket
import stat
import struct
import sys
import time
import zlib

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PublicProcessFixture import PublicProcessFixture, FixtureConfig, private_file
from PublicCohort import PublicCohort
from PublicProducerControl import PublicProducerControl, ProducerConfig

SECOND = 1_000_000_000
ORIGINAL_SETUP_SECONDS = 200
OBSERVATION_RESERVE_SECONDS = 100
MAX_SETUP_SECONDS = 500
PRODUCER_MAX_SECONDS = ORIGINAL_SETUP_SECONDS + OBSERVATION_RESERVE_SECONDS
TOTAL = 6_000_000
NORMAL = 1_200_000
U64 = (1 << 64) - 1
HOT_NAMES = ("offered uniqueOffered apiAccepted apiRejected confirmedInWindow "
             "boundaryUnknown outsideWindow binBoundaryUnknown walAdmitted ingressRejected "
             "completionRejected outcomeUnknown unknown unknownReceipts applied gap duplicate "
             "stale conflict notMember invalid domainReject workerOverload malformedReceipt "
             "callbacksPending peakPending auditOverflow unresolved generatorMissed "
             "maxOfferLatenessNanos lastOfferedMono").split()
HOT_STATUS_NAMES = ("observerErrors physicalCaptures peakPhysicalCaptures liveSlots "
                    "awaitingReceipts peakSlots peakAwaitingReceipts pollTurns receiptLookups "
                    "unchangedSkips recordChanges exceptionalApiCalls bracketSampleCount "
                    "bracketSeen0 bracketSeen1").split()


class ControllerError(RuntimeError):
    """Fixed diagnostics exclude credentials, raw payloads and SQL."""


def require(value, text):
    if not value:
        raise ControllerError(text)


def uint(raw, offset, width=8):
    return int.from_bytes(raw[offset:offset + width], "big")


def zeros(raw, first, last):
    return not any(raw[first:last])


@dataclass(frozen=True)
class Binding:
    nonce: bytes
    source: bytes
    pid: int
    birth: int

    def valid(self):
        return (isinstance(self.nonce, bytes) and len(self.nonce) == 16 and any(self.nonce)
                and isinstance(self.source, bytes) and len(self.source) == 32 and any(self.source)
                and type(self.pid) is int and 0 < self.pid <= U64
                and type(self.birth) is int and 0 < self.birth <= U64)


def header(raw, binding, magic, opcode, hot=False):
    require(binding.valid() and len(raw) >= 96 and raw[:8] == magic
            and uint(raw, 8, 2) == 1 and raw[10] == opcode and zeros(raw, 11, 16),
            "observation header differs")
    require(raw[16:32] == binding.nonce and raw[32:64] == binding.source
            and (uint(raw, 64), uint(raw, 72)) == (binding.pid, binding.birth),
            "observation run binding differs")
    expected = (TOTAL, 100_000, 10_000) if hot else (1000, 1200, 50_000_000)
    require((uint(raw, 80, 4), uint(raw, 84, 4), uint(raw, 88)) == expected,
            "original observation dimensions differ")


def command(binding, opcode, normal=None, hot=None):
    require(binding.valid() and opcode in (1, 2, 3), "invalid observation command")
    size = 16112 if normal is not None else 96
    raw = bytearray(size)
    raw[:8] = b"HOTOCTL1" if hot is True else b"NACKCTL1"
    struct.pack_into("!HB", raw, 8, 1, opcode)
    raw[16:32], raw[32:64] = binding.nonce, binding.source
    struct.pack_into("!QQ", raw, 64, binding.pid, binding.birth)
    struct.pack_into("!IIQ", raw, 80, *((TOTAL, 100_000, 10_000) if hot is True
                                     else (1000, 1200, 50_000_000)))
    if normal is not None:
        require(opcode == 1 and len(normal) == 1000 and tuple(sorted(set(normal))) == normal
                and all(len(x) == 2 and all(type(v) is int and 0 < v <= U64 for v in x)
                        for x in (*normal, hot)) and hot not in normal,
                "invalid fixed observation cohort")
        for i, identity in enumerate((*normal, hot)):
            struct.pack_into("!QQ", raw, 96 + i * 16, *identity)
    else:
        require(opcode != 1 or hot is True, "ARM requires the entire original cohort")
    return bytes(raw)


@dataclass(frozen=True)
class NormalStatus:
    raw: bytes
    flags: int
    expected: int
    seen: int
    missing: int
    warm_rooms: int
    errors: tuple
    warm: int
    start: int
    end: int
    tail: int
    p99: int | None


def normal_fields(raw, live):
    flags = uint(raw, 96, 4)
    expected, seen, missing, warm_rooms, *errors = struct.unpack_from("!7Q", raw, 104)
    warm, start, end, tail = struct.unpack_from("!4Q", raw, 160)
    present, upper = raw[192], uint(raw, 200)
    require(flags <= (63 if live else 127) and zeros(raw, 100, 104)
            and expected == NORMAL and seen <= expected and missing == expected - seen
            and warm_rooms <= 1000 and present <= 1 and zeros(raw, 193, 200)
            and (present or upper == 0) and not (live and (present or upper)),
            "invalid NORMAL scalar report")
    require((flags & 2 and 0 <= warm <= (1 << 63) - 1 - 100 * SECOND
             and start == warm + 10 * SECOND and end == start + 60 * SECOND
             and tail == end + 30 * SECOND) or
            (not flags & 2 and warm == start == end == tail == 0 and not flags & 52),
            "NORMAL original window differs")
    return NormalStatus(bytes(raw[:208]), flags, expected, seen, missing, warm_rooms,
                        tuple(errors), warm, start, end, tail, upper if present else None)


def decode_normal_status(raw, binding, opcode=2):
    require(isinstance(raw, bytes) and len(raw) == 208, "NORMAL status length differs")
    header(raw, binding, b"NACKCTL1", opcode)
    return normal_fields(raw, True)


def decode_hot_status(raw, binding):
    require(isinstance(raw, bytes) and len(raw) == 640, "HOT status length differs")
    header(raw, binding, b"HOTOSTA1", 1, True)
    return hot_fields(raw)


def hot_fields(raw):
    flags, start, end = uint(raw, 96, 4), uint(raw, 104), uint(raw, 112)
    require(flags <= 255 and zeros(raw, 100, 104) and zeros(raw, 624, 640),
            "HOT status reserved fields differ")
    require((not flags & 2 and start == end == 0) or
            (flags & 3 == 3 and 0 < start <= (1 << 63) - 1 - 60 * SECOND
             and end == start + 60 * SECOND), "HOT original window differs")
    counts = dict(zip(HOT_NAMES, struct.unpack_from("!31Q", raw, 120)))
    counts["lastOfferedMono"] = struct.unpack_from("!q", raw, 360)[0]
    counts["apiErrors"] = struct.unpack_from("!5Q", raw, 368)
    counts["completionErrors"] = struct.unpack_from("!5Q", raw, 408)
    counts["preAhFailures"] = struct.unpack_from("!7Q", raw, 448)
    status = dict(zip(HOT_STATUS_NAMES, struct.unpack_from("!15Q", raw, 504)))
    return MappingProxyType(dict(flags=flags, start=start, end=end,
                                 counts=MappingProxyType(counts), **status))


def artifact_header(raw, size, footer, binding, magic, ending, hot=False):
    require(isinstance(raw, bytes) and len(raw) == size, "artifact length differs")
    header(raw, binding, magic, 0, hot)
    require(raw[footer:footer + 8] == ending and uint(raw, footer + 8) == size
            and zeros(raw, footer + 20, size)
            and uint(raw, footer + 16, 4) == zlib.crc32(memoryview(raw)[:footer]),
            "artifact CRC or footer differs")


@dataclass(frozen=True)
class NormalArtifact:
    status: NormalStatus
    hot: tuple
    rows: tuple
    bitmap: memoryview
    buckets: tuple
    histogram: tuple


def decode_normal_artifact(raw, binding):
    artifact_header(raw, 215536, 215504, binding, b"NACKRPT1", b"NACKEND1")
    status = normal_fields(raw, False)
    require((uint(raw, 224, 4), uint(raw, 228, 4), uint(raw, 232, 4),
             uint(raw, 236, 4), uint(raw, 240), uint(raw, 248), uint(raw, 256),
             uint(raw, 264)) == (1000, 64, 18750, 116, 215536,
                                10 * SECOND, 60 * SECOND, 30 * SECOND)
            and zeros(raw, 272, 512), "NORMAL artifact layout differs")
    hot = (uint(raw, 208), uint(raw, 216))
    rows = []
    for i in range(1000):
        at = 512 + i * 64
        row = struct.unpack_from("!7Q", raw, at) + (raw[at + 56],)
        require(row[0] and row[1] and row[2] < (1 << 63) and row[7] <= 1
                and zeros(raw, at + 57, at + 64), "invalid NORMAL schedule row")
        rows.append(row)
    require(hot[0] and hot[1] and tuple((x[0], x[1]) for x in rows) ==
            tuple(sorted({(x[0], x[1]) for x in rows})) and hot not in
            {(x[0], x[1]) for x in rows}, "NORMAL cohort identities differ")
    return NormalArtifact(status, hot, tuple(rows), memoryview(raw)[64512:214512],
                          struct.unpack_from("!116Q", raw, 214512),
                          struct.unpack_from("!8Q", raw, 215440))


@dataclass(frozen=True)
class HotArtifact:
    status: object
    identity: tuple
    gateway: bytes
    bitmap: memoryview
    offers: tuple
    accepted: tuple
    samples: tuple


def decode_hot_artifact(raw, binding):
    artifact_header(raw, 802128, 802096, binding, b"HOTOART1", b"HOTOEND1", True)
    status = hot_fields(raw)
    length = uint(raw, 688, 2)
    identity = struct.unpack_from("!6Q", raw, 640)
    require(all(identity) and 1 <= length <= 128 and zeros(raw, 690, 696)
            and zeros(raw, 696 + length, 824) and zeros(raw, 876, 880)
            and zeros(raw, 928, 1024), "HOT identity or reserved fields differ")
    require(struct.unpack_from("!6I", raw, 824) == (750000, 6000, 128, 24, 1024, 32)
            and struct.unpack_from("!3Q", raw, 848) == (802128, 60 * SECOND, 30 * SECOND)
            and uint(raw, 872, 4) == 2048
            and struct.unpack_from("!2I5Q", raw, 880) ==
            (48, 15, 1024, 751024, 775024, 799024, 802096),
            "HOT artifact layout differs")
    masks = (status["bracketSeen0"], status["bracketSeen1"])
    require(status["bracketSampleCount"] == sum(x.bit_count() for x in masks),
            "HOT boundary sample count differs")
    for i in range(128):
        sample = struct.unpack_from("!3q", raw, 799024 + i * 24)
        if masks[i // 64] & (1 << (i % 64)):
            sequence = i + 1 if i < 64 else TOTAL - 127 + i
            require(status["flags"] & 2 and
                    sample[0] == status["start"] + (sequence - 1) * 10000 and
                    0 <= sample[1] <= sample[2], "HOT boundary sample differs")
        else:
            require(sample == (0, 0, 0), "HOT absent boundary sample is nonzero")
    return HotArtifact(status, identity, raw[696:696 + length],
                       memoryview(raw)[1024:751024],
                       struct.unpack_from("!6000I", raw, 751024),
                       struct.unpack_from("!6000I", raw, 775024),
                       tuple(struct.unpack_from("!3q", raw, 799024 + i * 24) for i in range(128)))


def normal_gate(value, identities, hot):
    s = value.status
    if (s.flags & 119 != 119 or s.seen != NORMAL or s.missing or s.warm_rooms != 1000
            or any(s.errors) or value.hot != hot or
            tuple((r[0], r[1]) for r in value.rows) != identities or
            not all(x == 255 for x in value.bitmap)):
        return None
    for i, row in enumerate(value.rows):
        _, _, first, last, low, high, offset, warm = row
        before = lambda t: max(0, (t - first + 49_999_999) // 50_000_000)
        if (first > s.start or not warm or low != before(s.start) + 1
                or high != before(s.end) or high - low != 1199
                or offset != i * 1200 or last < high):
            return None
    total, samples, over, overflow, lag, missing, invalid, saturated = value.histogram
    if (total != NORMAL or samples != NORMAL or sum(value.buckets) != NORMAL or overflow
            or missing or invalid or saturated or over != sum(value.buckets[100:])):
        return None
    cumulative, upper = 0, None
    for i, count in enumerate(value.buckets):
        cumulative += count
        if upper is None and cumulative >= NORMAL - NORMAL // 100:
            upper = (i + 1) * 100000 if i < 100 else 10000000 << (i - 99)
    return upper if upper == s.p99 and upper <= 10_000_000 else None


def hot_conservation(value):
    s, c = value.status, value.status["counts"]
    terminals = sum(c[n] for n in HOT_NAMES[14:24])
    return (c["offered"] == c["apiAccepted"] + c["apiRejected"]
            and c["apiRejected"] == sum(c["apiErrors"])
            and c["apiAccepted"] == c["walAdmitted"] + c["ingressRejected"] +
            c["completionRejected"] + c["outcomeUnknown"]
            and sum(c["completionErrors"]) == c["completionRejected"] + c["outcomeUnknown"]
            and c["walAdmitted"] == terminals + c["unknownReceipts"] + c["unresolved"]
            and c["offered"] == c["confirmedInWindow"] + c["boundaryUnknown"] + c["outsideWindow"]
            and c["confirmedInWindow"] == sum(value.offers) + c["binBoundaryUnknown"]
            and all(a <= b for a, b in zip(value.accepted, value.offers))
            and sum(value.accepted) <= c["apiAccepted"])


def hot_gate(value, producer, hot, member, normal_status):
    s, c = value.status, value.status["counts"]
    if (s["flags"] & 251 != 251 or s["observerErrors"] or s["physicalCaptures"]
            or s["liveSlots"] or s["awaitingReceipts"] or s["exceptionalApiCalls"]
            or any(c["preAhFailures"]) or not hot_conservation(value)
            or value.identity[:2] != hot or value.identity[2] != member.player
            or value.identity[4] != member.epoch
            or (s["start"], s["end"]) != (normal_status.start, normal_status.end)
            or not producer.transport_complete
            or c["offered"] != TOTAL or c["uniqueOffered"] != TOTAL
            or c["confirmedInWindow"] != TOTAL or not c["walAdmitted"] or not c["applied"]
            or any(c[n] for n in ("generatorMissed", "boundaryUnknown", "outsideWindow",
                   "callbacksPending", "unknown", "unresolved", "auditOverflow", *HOT_NAMES[15:24]))
            or not all(x == 255 for x in value.bitmap)
            or s["bracketSampleCount"] != 128 or
            (s["bracketSeen0"], s["bracketSeen1"]) != (U64, U64)):
        return False
    for i, (due, before, after) in enumerate(value.samples):
        sequence = i + 1 if i < 64 else TOTAL - 127 + i
        sent_sequence, sent_due, sent_before, sent_after = producer.samples[i]
        if (sent_sequence != sequence or due != s["start"] + (sequence - 1) * 10000
                or sent_due != due or not due <= sent_before <= sent_after
                or not sent_before <= before <= after < s["end"]):
            return False
    return True


@dataclass(frozen=True)
class RunSpec:
    fixture: FixtureConfig
    producer: ProducerConfig
    operations_port: int
    playing_workers: int = 32
    measurement_setup_seconds: int | None = None

    @property
    def setup_guard_seconds(self):
        if self.measurement_setup_seconds is None:
            return ORIGINAL_SETUP_SECONDS
        return self.measurement_setup_seconds

    @property
    def whole_guard_seconds(self):
        return self.setup_guard_seconds + OBSERVATION_RESERVE_SECONDS

    def __post_init__(self):
        require(type(self.playing_workers) is int and 2 <= self.playing_workers <= 32,
                "invalid Playing setup workers")
        require(self.fixture.storage_workers >= 2,
                "public setup requires a reserved Storage worker")
        require(self.measurement_setup_seconds is None or
                (type(self.measurement_setup_seconds) is int and
                 ORIGINAL_SETUP_SECONDS < self.measurement_setup_seconds <= MAX_SETUP_SECONDS),
                "invalid bounded measurement setup")
        f, p = self.fixture, self.producer
        require(f.repository == ROOT and f.max_run_seconds == self.whole_guard_seconds and
                p.repository == f.repository and p.root == f.root
                and type(self.operations_port) is int and 0 < self.operations_port <= 65535
                and self.operations_port not in f.ports.values(), "invalid immutable run configuration")
        env = f.observation_environment
        require(env.get("ARENA_NORMAL_ACK_CAPTURE") == "1"
                and env.get("ARENA_NORMAL_ACK_OPERATIONS_PORT") == str(self.operations_port)
                and env.get("ARENA_NORMAL_ACK_RUN_NONCE") == p.nonce.hex()
                and env.get("ARENA_NORMAL_ACK_SOURCE_PIN") == p.source_pin.hex()
                and f.capacity_environment.get("ARENA_BATTLE_TICKS") == "100000",
                "run profile does not bind the original observation model")
        require(Path(env.get("ARENA_NORMAL_ACK_REPORT_DIR", "")).is_relative_to(f.root),
                "report directory must be fixture owned")


class Operations:
    """One fresh bounded private exchange at a time, with no mutation retry."""
    def __init__(self, spec, fixture, binding, deadline, now_ns=time.monotonic_ns, connect=None):
        from shared.runtime.protocol import Protocol
        self.protocol = Protocol(spec.fixture.build / "shared/generated/rpc.desc")
        self.port, self.binding, self.deadline = spec.operations_port, binding, deadline
        self.token = fixture.tokens["ARENA_OPERATIONS_TOKEN"]
        self.now = now_ns
        self.connect = socket.create_connection if connect is None else connect
        self.sequence = 0
        self.peer = None
        self.last_response_status = None

    def _left(self, end):
        value = min(end, self.deadline) - self.now()
        require(value > 0, "private control absolute deadline expired")
        return value / SECOND

    def call(self, method, payload, phase_end):
        require(self.peer is None, "private control exchange overlaps")
        self.sequence += 1
        self.last_response_status = None
        end = min(self.now() + SECOND, self.deadline, phase_end)
        request = self.protocol.Request(
            request_id=self.sequence, correlation_id="d35-control-" + str(self.sequence),
            deadline_unix_ms=time.time_ns() // 1_000_000 + max(1, int(self._left(end) * 1000)),
            method=method, payload=payload, service_token=self.token,
            protocol_version=1, caller_service="operations", target_service="lobby",
            service_path=["operations"])
        raw = request.SerializeToString()
        require(len(raw) + 4 <= 17408, "private request frame exceeds fixed bound")
        self.peer = self.connect(("127.0.0.1", self.port), timeout=min(.2, self._left(end)))
        try:
            data, offset = struct.pack("!I", len(raw)) + raw, 0
            while offset < len(data):
                self.peer.settimeout(self._left(end))
                try:
                    count = self.peer.send(memoryview(data)[offset:])
                except InterruptedError:
                    continue
                require(count > 0, "private request write closed")
                offset += count
            def exact(size):
                result = bytearray()
                while len(result) < size:
                    self.peer.settimeout(self._left(end))
                    try:
                        part = self.peer.recv(size - len(result))
                    except InterruptedError:
                        continue
                    require(part, "private reply ended early")
                    result.extend(part)
                return bytes(result)
            size = uint(exact(4), 0, 4)
            require(0 < size <= 17404, "private reply frame exceeds fixed bound")
            response = self.protocol.Response.FromString(exact(size))
            require(response.request_id == request.request_id and
                    response.correlation_id == request.correlation_id and
                    response.protocol_version == 1 and not response.keep_alive,
                    "private response metadata differs")
            self.last_response_status = int(response.status)
            require(response.status == 0, "private operation returned non-OK status")
            while True:
                self.peer.settimeout(self._left(end))
                try:
                    extra = self.peer.recv(1)
                except InterruptedError:
                    continue
                require(not extra, "private response has extra bytes")
                break
            self._left(end)
            return bytes(response.payload)
        finally:
            self.close()

    def close(self):
        peer, self.peer = self.peer, None
        if peer is not None:
            peer.close()


class Monitor:
    """One bounded sampler owns fixture snapshots while the producer runs."""
    def __init__(self, fixture, deadline, now_ns=time.monotonic_ns):
        import threading
        self.fixture, self.deadline, self.now = fixture, deadline, now_ns
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name="d35-public-monitor")
        self.failure = None
        self.start_attempted = self.closed = False
        self.peaks = {role: 0 for role in fixture.roles}
        self.samples = 0

    def _run(self):
        from PublicProcessFixture import process_identity, bounded_bytes
        try:
            while not self.stop_event.is_set():
                require(self.now() < self.deadline, "monitor exceeded original fixture deadline")
                self.fixture.snapshot()
                for role, identity in self.fixture.roles.items():
                    before = process_identity(identity.pid)
                    raw = bounded_bytes(Path("/proc") / str(identity.pid) / "statm", 512)
                    after = process_identity(identity.pid)
                    require(before.birth == after.birth == identity.birth, "RSS process lifetime changed")
                    fields = raw.split()
                    require(len(fields) >= 2 and fields[1].isdigit(), "invalid RSS evidence")
                    self.peaks[role] = max(self.peaks[role], int(fields[1]) * os.sysconf("SC_PAGE_SIZE"))
                self.samples += 1
                self.stop_event.wait(.1)
        except BaseException:
            self.failure = "process monitor failed"

    def start(self):
        require(not self.start_attempted and not self.closed, "monitor starts only once")
        self.start_attempted = True
        self.thread.start()

    def close(self):
        self.stop_event.set()
        if self.thread.ident is None:
            require(not self.start_attempted, "monitor thread start outcome is unproven")
        else:
            self.thread.join(timeout=2)
            require(not self.thread.is_alive(), "monitor owner did not join")
        self.closed = True  # Physical retirement is independent of sample validity.
        require(self.failure is None, "live process or source attestation failed")


def read_artifact(directory, filename, size):
    require(directory.is_absolute() and directory.resolve(strict=True) == directory,
            "artifact directory is not canonical")
    info = directory.stat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and
            stat.S_IMODE(info.st_mode) == 0o700, "artifact directory is not private")
    fd = os.open(directory / filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1
                and info.st_size == size, "artifact file identity differs")
        raw = bytearray()
        while len(raw) < size:
            try:
                part = os.read(fd, size - len(raw))
            except InterruptedError:
                continue
            require(part, "artifact truncated")
            raw.extend(part)
        require(not os.read(fd, 1), "artifact grew beyond fixed length")
        after = os.fstat(fd)
        require((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns) ==
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns),
                "artifact changed while reading")
        return bytes(raw)
    finally:
        os.close(fd)


def gateway_admission(fixture):
    files = tuple(fixture.logs.glob("gateway-*-0.log"))
    require(len(files) == 1, "Gateway lifetime log differs")
    row = None
    fd = os.open(files[0], os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_size <= fixture.config.log_file_limit_bytes,
                "Gateway lifetime log exceeds its read bound")
        remaining = info.st_size
        while remaining:
            maximum = min(remaining, 4096)
            line = stream.readline(maximum + 1)
            require(0 < len(line) <= maximum and line.endswith(b"\n"),
                    "invalid Gateway log line")
            remaining -= len(line)
            if not line.startswith(b"connection_admission "):
                continue
            require(row is None, "duplicate Gateway admission summary")
            pairs = [word.split(b"=", 1) for word in line.split()[1:]]
            require(all(len(x) == 2 and x[1].isdigit() for x in pairs),
                    "invalid Gateway connection evidence")
            row = {key.decode("ascii"): int(value) for key, value in pairs}
            require(len(pairs) == len(row) and
                    set(row) == {"active", "peak", "rejected", "global", "per_ip", "local", "not_ready"},
                    "Gateway connection evidence fields differ")
        after = os.fstat(stream.fileno())
        require((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns) ==
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns),
                "Gateway log changed while reading")
    require(row is not None, "missing unique Gateway admission summary")
    return row


def run(spec, *, fixture_factory=PublicProcessFixture, cohort_factory=PublicCohort,
        producer_factory=PublicProducerControl, operations_factory=Operations,
        monitor_factory=Monitor, reader=read_artifact, admission_reader=gateway_admission,
        now_ns=time.monotonic_ns, sleep=time.sleep):
    """Execute one public run; every owner is retained before its fallible start."""
    original = now_ns()
    bounded_setup = spec.measurement_setup_seconds is not None
    setup_deadline = original + spec.setup_guard_seconds * SECOND
    deadline = original + spec.whole_guard_seconds * SECOND
    fixture = cohort = producer = operations = monitor = None
    normal = hot = member = binding = produced = warm_status = None
    result = {"scope": "fully public load evidence; observer heap qualification is separate",
              "full_day35_acceptance": False, "observer_heap_qualified": False,
              "original_load_gates": False, "phases": [], "cleanup_errors": [],
              "setup_playing_workers": spec.playing_workers,
              "setup_profile": "bounded-setup" if bounded_setup else "original-300s",
              "setup_guard_seconds": spec.setup_guard_seconds,
              "whole_guard_seconds": spec.whole_guard_seconds}
    failure = None
    observation_step = None
    def phase(name):
        require(now_ns() < deadline, "whole fixture deadline expired")
        result["phases"].append(name)
    try:
        phase("prepare")
        fixture = fixture_factory(replace(spec.fixture, public_measurement_logs=bounded_setup))
        fixture.prepare()
        phase("six-role-start")
        fixture.start()
        require(set(fixture.roles) == {"storage", "auth", "room-a", "room-b", "lobby", "gateway"},
                "fixture does not own exactly six service roles")
        # Each password login performs sequential account/player SQL work.
        # Keep one physical Storage worker free for its own SQL health probe;
        # the ready initial ID block is not consumed until matching begins.
        # MatchJoin keeps two SQL permits independently of Playing concurrency.
        setup_workers = min(32, spec.fixture.storage_workers - 1,
                            int(spec.fixture.capacity_environment.get("ARENA_AUTH_WORKERS", "4")))
        cohort = cohort_factory(fixture.seed, spec.fixture.ports["gateway"],
                                workers=setup_workers, playing_workers=spec.playing_workers,
                                 match_join_slots=2,
                                deadline_monotonic=(setup_deadline if bounded_setup else deadline) / SECOND)
        phase("public-cohort")
        rooms = tuple(cohort.start())
        result["cohort_elapsed_ns"] = now_ns() - original
        require(len(rooms) == 1001 and len(cohort.players) == 2002,
                "public cohort cardinality differs")
        require(len({(room.room, room.incarnation) for room in rooms}) == 1001 and
                len({p for room in rooms for p in room.members}) == 2002 and
                sum(len(room.members) for room in rooms) == 2002,
                "public rooms are not disjoint")
        rooms = tuple(sorted(rooms, key=lambda room: (room.room, room.incarnation)))
        hot = rooms[-1]
        normal = tuple((room.room, room.incarnation) for room in rooms[:-1])
        require(len(hot.members) == 2 and hot.members == tuple(sorted(hot.members))
                and tuple(hot.snapshot["players"]) == hot.members, "HOT member order differs")
        member = cohort.players[hot.members[0]]
        require(hot.snapshot["players"][member.player]["session"] == member.session,
                "HOT signed session differs")
        lobby = fixture.roles["lobby"]
        binding = Binding(spec.producer.nonce, spec.producer.source_pin, lobby.pid, lobby.birth)
        # The fixture's generated seed nonce is a separate owner identity; record the exact join.
        result.update(fixture_nonce=fixture.nonce, observation_nonce=binding.nonce.hex(),
                      source_pin=binding.source.hex(), lobby_pid=lobby.pid, lobby_birth=lobby.birth,
                      normal=normal, hot=(hot.room, hot.incarnation), member0=member.player,
                      member0_session=member.session, member0_session_epoch=member.epoch,
                      member0_membership_epoch=hot.snapshot["players"][member.player]["epoch"])
        producer_deadline = deadline
        if bounded_setup:
            setup_now = now_ns()
            require(setup_now <= setup_deadline, "bounded setup deadline exceeded before takeover")
            producer_deadline = min(deadline, setup_now + PRODUCER_MAX_SECONDS * SECOND)
        producer = producer_factory(spec.producer, producer_deadline)
        phase("takeover")
        producer.start(cohort, member.player)
        result["takeover_elapsed_ns"] = now_ns() - original
        fixture.snapshot()
        pre_arm = now_ns()
        result["pre_arm_elapsed_ns"] = pre_arm - original
        require(pre_arm <= setup_deadline, "insufficient original run guard before ARM")
        operations = operations_factory(spec, fixture, binding, deadline, now_ns=now_ns)
        phase("single-arm")
        observation_step = "normal_arm_request"
        raw = operations.call("lobby.normal_ack.arm",
                              command(binding, 1, normal, (hot.room, hot.incarnation)), deadline)
        observation_step = "normal_arm_response"
        warm_status = decode_normal_status(raw, binding, 1)
        # Scalar HOT status verifies paired begin without extending any window.
        observation_step = "hot_status_request"
        raw = operations.call("lobby.hot_offer.status",
                              command(binding, 1, hot=True), warm_status.start)
        observation_step = "hot_status_response"
        h = decode_hot_status(raw, binding)
        require(h["flags"] & 3 == 3 and (h["start"], h["end"]) ==
                (warm_status.start, warm_status.end), "paired HOT clock differs")
        observation_step = None
        while True:
            phase("warm")
            s = warm_status
            result["normal_warm_status"] = {
                "warm_rooms": s.warm_rooms, "flags": s.flags, "errors": s.errors,
                "warm_ns": s.warm, "start_ns": s.start, "end_ns": s.end, "tail_ns": s.tail,
            }
            require(not any(s.errors) and s.flags & 24 == 0 and s.tail <= producer_deadline,
                    "NORMAL warmup failed or original tail exceeds guard")
            if s.flags & 7 == 7 and s.warm_rooms == 1000:
                break
            require(now_ns() < s.start, "NORMAL original warmup expired")
            fixture.snapshot()
            sleep(min(.05, (s.start - now_ns()) / SECOND))
            raw = operations.call("lobby.normal_ack.status", command(binding, 2), s.start)
            newer = decode_normal_status(raw, binding)
            require((newer.warm, newer.start, newer.end, newer.tail) ==
                    (s.warm, s.start, s.end, s.tail), "NORMAL clock was retimed")
            warm_status = newer
        phase("single-go")
        producer.send_go(warm_status.raw, lobby, hot)
        monitor = monitor_factory(fixture, deadline, now_ns=now_ns)
        monitor.start()
        phase("public-hot")
        produced = producer.finish()
        result["producer_evidence"] = dict(getattr(producer, "evidence", {}))
        go = getattr(producer, "binding", None)
        if go is not None:
            result["producer_endpoint"] = dict(go.endpoint.__dict__)
        result["public_transport_complete"] = produced.transport_complete
        result["public_counts"] = dict(produced.counts)
        result["public_errors"] = produced.public_errors
        result["input_results"] = produced.input_results
        while now_ns() < warm_status.tail:
            sleep(min(.1, (warm_status.tail - now_ns()) / SECOND))
        monitor.close()
        result["rss_peak_observed_bytes"] = dict(monitor.peaks)
        result["rss_samples"] = monitor.samples
        result["rss_observation_scope"] = "sampled after GO before T0 through original T1+30s; not exact RSS maximum"
        monitor = None
        phase("tail-complete")
        final = decode_normal_status(operations.call("lobby.normal_ack.stop",
                                     command(binding, 3), deadline), binding, 3)
        require((final.start, final.end, final.tail) ==
                (warm_status.start, warm_status.end, warm_status.tail), "stop changed original clock")
    except BaseException as error:
        failure = error
        result["failure_kind"] = type(error).__name__
        if observation_step is not None:
            result["observation_failure_step"] = observation_step
            if type(error) is ControllerError:
                result["observation_failure_check"] = str(error)
            status = getattr(operations, "last_response_status", None)
            if status is not None:
                result["observation_response_status"] = status
    finally:
        monitor_closed = monitor is None
        if monitor is not None:
            try:
                monitor.close()
            except BaseException:
                result["cleanup_errors"].append(
                    "monitor validation failed after join" if monitor.closed else "monitor join unproven")
            monitor_closed = monitor.closed
        if operations is not None:
            try:
                operations.close()
            except BaseException:
                result["cleanup_errors"].append("private control close failed")
        producer_closed = producer is None
        if producer is not None:
            result["producer_evidence"] = dict(getattr(producer, "evidence", {}))
            try:
                producer.close()
                producer_closed = producer.closed
                result["producer_evidence"] = dict(getattr(producer, "evidence", {}))
            except BaseException:
                result["cleanup_errors"].append("producer ownership unproven")
        # Never stop a cohort/PG underneath an uncertain producer owner.
        if producer_closed and monitor_closed:
            cohort_closed = cohort is None
            if cohort is not None:
                try:
                    cohort.close()
                    cohort_closed = cohort.closed
                except BaseException:
                    result["cleanup_errors"].append("public cohort close failed")
            if fixture is not None and cohort_closed:
                try:
                    fixture.close()
                except BaseException:
                    result["cleanup_errors"].append("six-role/PG cleanup or attestation failed")
            elif not cohort_closed:
                result["cleanup_errors"].append("fixture retained for unresolved cohort")
        else:
            result["cleanup_errors"].append("fixture retained for unresolved producer or monitor")
    if failure is None and not result["cleanup_errors"]:
        try:
            require(now_ns() < deadline, "normal shutdown exceeded original fixture guard")
            directory = Path(spec.fixture.observation_environment["ARENA_NORMAL_ACK_REPORT_DIR"])
            suffix = binding.nonce.hex() + ".bin"
            n = decode_normal_artifact(reader(directory, "normal-ack-" + suffix, 215536), binding)
            h = decode_hot_artifact(reader(directory, "hot-offer-" + suffix, 802128), binding)
            upper = normal_gate(n, normal, (hot.room, hot.incarnation))
            hg = hot_gate(h, produced, (hot.room, hot.incarnation), member, n.status)
            require(h.identity[5] == hot.snapshot["players"][member.player]["epoch"],
                    "HOT membership epoch differs")
            result.update(normal_p99_upper_nanos=upper, normal_seen=n.status.seen,
                          hot_counts=dict(h.status["counts"]),
                          hot_external_connection=h.identity[3], hot_gateway_hex=h.gateway.hex(),
                          hot_transport_binding_scope="authoritative Service unique transport; public protocol does not expose internal Gateway connection ID",
                          original_hot_gate=hg, original_load_gates=upper is not None and hg,
                          gateway_admission=admission_reader(fixture),
                          physically_closed=fixture.closed and producer.closed)
        except BaseException as error:
            failure = error
            result["failure_kind"] = type(error).__name__
    if isinstance(cohort, PublicCohort):
        result["setup_timeout_retries"] = cohort.setup_retries
        result["setup_reconciled_ready"] = cohort.reconciled_ready
        if cohort.setup_failure is not None:
            result["setup_failure"] = cohort.setup_failure
    if fixture is not None and fixture.root_owned:
        with private_file(spec.fixture.root / "public-fairness-result.json") as stream:
            json.dump(result, stream, indent=2, sort_keys=True)
    if failure is not None or result["cleanup_errors"]:
        raise ControllerError("public controller failed; retain private ownership and evidence") from None
    return result


def main():
    import argparse
    parser = argparse.ArgumentParser(description="One immutable public Day35 run; no workload overrides")
    parser.add_argument("--spec", required=True)
    args = parser.parse_args()
    from PublicProcessFixture import bounded_bytes
    raw = bounded_bytes(Path(args.spec), 1024 * 1024)
    value = json.loads(raw)
    required = {"fixture", "producer", "operations_port"}
    optional = {"playing_workers", "measurement_setup_seconds"}
    require(isinstance(value, dict) and required <= value.keys() <= required | optional,
            "controller spec fields differ")
    f = value["fixture"]
    for key in ("repository", "build", "python", "pg_bin", "root", "pg_share", "pg_lib"):
        if f.get(key) is not None:
            f[key] = Path(f[key])
    p = value["producer"]
    for key in ("executable", "repository", "root"):
        p[key] = Path(p[key])
    p["nonce"], p["source_pin"] = bytes.fromhex(p["nonce"]), bytes.fromhex(p["source_pin"])
    result = run(RunSpec(FixtureConfig(**f), ProducerConfig(**p), value["operations_port"],
                         playing_workers=value.get("playing_workers", 32),
                         measurement_setup_seconds=value.get("measurement_setup_seconds")))
    print(json.dumps({k: result[k] for k in ("scope", "original_load_gates", "full_day35_acceptance",
                                            "observer_heap_qualified")}, sort_keys=True))
    return 0 if result["original_load_gates"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

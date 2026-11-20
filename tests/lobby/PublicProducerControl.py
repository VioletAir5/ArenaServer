"""Own one inherited HOT transport producer; public evidence never proves AH acceptance."""
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
import os
import signal
import socket
import struct
import subprocess
import time

from PublicProcessFixture import (bounded_bytes, file_digest, file_identity,
                                  process_identity, process_details, group_members)

TOTAL = 6_000_000
# Match pendingLimit in PublicHotWire.h. The Authority window is separate.
PEAK_OUTSTANDING_LIMIT = 131_072
SECOND = 1_000_000_000
LOG_LIMIT = 4 * 1024 * 1024
I64 = (1 << 63) - 1
COUNTERS = ("generated", "enqueued", "written", "replies", "sent_bytes", "received_bytes",
            "send_calls", "receive_calls", "send_would_block", "receive_would_block",
            "send_interrupted", "receive_interrupted", "late_wakeups", "maximum_wake_lag",
            "unresolved_at_close", "unsent_at_end", "final_write_crossings", "control_extra_bytes",
            "send_zero", "receive_eof")


class ProducerError(RuntimeError):
    """Fixed diagnostics exclude credentials, source contents and child output."""


def require(condition, message):
    if not condition:
        raise ProducerError(message)


def _uint(value, bits=64):
    return type(value) is int and 0 <= value < (1 << bits)


def _header(raw, size, kind):
    require(isinstance(raw, bytes) and len(raw) == size and
            struct.unpack_from("!IHH", raw) == (0x41524850, 1, kind),
            "invalid producer control header")


@dataclass(frozen=True)
class Endpoint:
    local_address: int
    peer_address: int
    local_port: int
    peer_port: int

    def valid(self):
        return self.local_address == self.peer_address == 0x7f000001 and \
            _uint(self.local_port, 16) and _uint(self.peer_port, 16) and \
            self.local_port > 0 and self.peer_port > 0


def _endpoint(raw, offset):
    value = Endpoint(*struct.unpack_from("!IIHH", raw, offset))
    require(value.valid(), "invalid producer endpoint")
    return value


@dataclass(frozen=True)
class Takeover:
    pid: int
    birth: int
    uid: int
    socket_type: int
    monotonic_ns: int
    boot: bytes
    endpoint: Endpoint
    clock_id: int
    parent_pid: int
    parent_uid: int


def decode_takeover(raw):
    _header(raw, 128, 1)
    require(not any(raw[84:]), "nonzero takeover reserved bytes")
    pid, birth, uid, kind, mono = struct.unpack_from("!QQIIQ", raw, 8)
    clock_id, parent, parent_uid = struct.unpack_from("!IQI", raw, 68)
    result = Takeover(pid, birth, uid, kind, mono, raw[40:56], _endpoint(raw, 56),
                      clock_id, parent, parent_uid)
    require(pid > 0 and birth > 0 and parent > 0 and uid == parent_uid and
            kind == socket.SOCK_STREAM and clock_id == time.CLOCK_MONOTONIC and
            0 <= mono <= I64 and any(result.boot), "invalid producer takeover identity")
    return result


@dataclass(frozen=True)
class GoBinding:
    nonce: bytes
    source: bytes
    boot: bytes
    controller_pid: int
    controller_birth: int
    lobby_pid: int
    lobby_birth: int
    producer_pid: int
    producer_birth: int
    start_ns: int
    end_ns: int
    endpoint: Endpoint
    room: int
    incarnation: int
    members: tuple
    position_limit: int


def encode_go(value):
    require(all(isinstance(v, bytes) and len(v) == size and any(v)
                for v, size in ((value.nonce, 16), (value.source, 32), (value.boot, 16))),
            "invalid GO binding bytes")
    identities = (value.controller_pid, value.controller_birth, value.lobby_pid, value.lobby_birth,
                  value.producer_pid, value.producer_birth, value.room, value.incarnation)
    require(all(_uint(v) and v > 0 for v in identities) and value.endpoint.valid() and
            type(value.start_ns) is int and 0 <= value.start_ns <= I64 - 60 * SECOND and
            value.end_ns == value.start_ns + 60 * SECOND and
            type(value.position_limit) is int and 0 < value.position_limit < (1 << 31) and
            len(value.members) == 2 and all(len(m) == 3 and all(_uint(v) and v > 0 for v in m)
                                          for m in value.members) and
            value.members[0][0] < value.members[1][0] and
            value.members[0][1] != value.members[1][1], "invalid GO identity or original schedule")
    raw = bytearray(256)
    struct.pack_into("!IHH", raw, 0, 0x41524850, 1, 2)
    raw[8:24], raw[24:56], raw[56:72] = value.nonce, value.source, value.boot
    struct.pack_into("!8Q", raw, 72, *identities[:6], value.start_ns, value.end_ns)
    struct.pack_into("!IIHH", raw, 136, value.endpoint.local_address, value.endpoint.peer_address,
                     value.endpoint.local_port, value.endpoint.peer_port)
    struct.pack_into("!8Q", raw, 148, value.room, value.incarnation,
                     *value.members[0], *value.members[1])
    struct.pack_into("!I", raw, 212, value.position_limit)
    return bytes(raw)


@dataclass(frozen=True)
class ProducerResult:
    raw: bytes
    failure: int
    system_error: int
    flags: int
    wire_error: int
    peak_outstanding: int
    counts: object
    input_results: tuple
    public_errors: tuple
    samples: tuple

    @property
    def transport_complete(self):
        return bool(self.flags & 16)


def decode_result(raw, binding):
    _header(raw, 8192, 3)
    require(not any(raw[124:128]) and not any(raw[424:512]) and not any(raw[4608:]),
            "nonzero RESULT reserved bytes")
    require((raw[8:24], raw[24:56], raw[56:72]) ==
            (binding.nonce, binding.source, binding.boot) and
            struct.unpack_from("!4Q", raw, 72) ==
            (binding.producer_pid, binding.producer_birth, binding.start_ns, binding.end_ns),
            "producer RESULT binding differs")
    failure, error, flags, wire, peak = struct.unpack_from("!5I", raw, 104)
    require(failure <= 19 and error < (1 << 31) and flags <= 31 and wire <= 8 and peak <= PEAK_OUTSTANDING_LIMIT,
            "invalid RESULT status")
    counts = dict(zip(COUNTERS, struct.unpack_from("!20Q", raw, 128)))
    inputs = struct.unpack_from("!8Q", raw, 288)
    errors = struct.unpack_from("!9Q", raw, 352)
    require(counts["replies"] <= counts["written"] <= counts["enqueued"] <=
            counts["generated"] <= TOTAL and max((*inputs, *errors)) <= TOTAL and
            sum(inputs) + sum(errors) == counts["replies"] and inputs[0] == 0 and
            counts["unresolved_at_close"] <= peak <= counts["enqueued"] and
            counts["enqueued"] == counts["replies"] + counts["unresolved_at_close"],
            "producer RESULT conservation failed")
    complete = failure == 0 and flags & 15 == 15 and \
        all(counts[name] == TOTAL for name in COUNTERS[:4]) and not counts["unresolved_at_close"]
    require(bool(flags & 16) == complete and (flags & 16 or failure != 0),
            "producer completion flags disagree")
    samples = []
    for i in range(128):
        sequence, reserved, due, before, after = struct.unpack_from("!IIQQQ", raw, 512 + i * 32)
        expected = i + 1 if i < 64 else TOTAL - 127 + i
        require(not reserved and max(due, before, after) <= I64, "invalid RESULT boundary sample")
        if sequence:
            require(flags & 2 and sequence == expected and sequence <= counts["written"] and
                    due == binding.start_ns + (sequence - 1) * 10_000 and due <= before <= after,
                    "producer sample ordinal or original due differs")
        else:
            require(not (due or before or after) and expected > counts["written"],
                    "producer omitted written boundary sample")
        samples.append((sequence, due, before, after))
    return ProducerResult(raw, failure, error, flags, wire, peak, MappingProxyType(counts),
                          inputs, errors, tuple(samples))


@dataclass(frozen=True)
class ProducerConfig:
    executable: Path
    repository: Path
    root: Path
    artifact_pin: str
    source_pins: object
    nonce: bytes
    source_pin: bytes

    def __post_init__(self):
        require(all(isinstance(p, Path) and p.is_absolute()
                    for p in (self.executable, self.repository, self.root)), "producer paths must be absolute")
        pins = dict(self.source_pins)
        require(0 < len(pins) <= 4096 and all(isinstance(k, str) and k and len(os.fsencode(k)) <= 4096 and not Path(k).is_absolute()
                and ".." not in Path(k).parts for k in pins), "invalid producer source manifest")
        for value in (self.artifact_pin, *pins.values()):
            require(isinstance(value, str) and len(value) == 64 and any(c != "0" for c in value) and
                    all(c in "0123456789abcdef" for c in value), "invalid producer file pin")
        require(isinstance(self.nonce, bytes) and len(self.nonce) == 16 and any(self.nonce) and
                isinstance(self.source_pin, bytes) and len(self.source_pin) == 32 and any(self.source_pin),
                "invalid producer run binding")
        object.__setattr__(self, "source_pins", MappingProxyType(pins))


def _boot_identity():
    raw = bounded_bytes(Path("/proc/sys/kernel/random/boot_id"), 37)
    require(len(raw) == 37 and raw[-1:] == b"\n" and
            all(raw[i:i + 1] == b"-" for i in (8, 13, 18, 23)), "invalid Linux boot evidence")
    text = raw[:-1].replace(b"-", b"")
    require(len(text) == 32 and all(c in b"0123456789abcdef" for c in text), "invalid Linux boot evidence")
    value = bytes.fromhex(text.decode("ascii"))
    require(any(value), "invalid Linux boot evidence")
    return value


def _process_uid(pid):
    return (Path("/proc") / str(pid)).stat().st_uid


def _fd_link(pid, descriptor):
    return os.readlink(Path("/proc") / str(pid) / "fd" / str(descriptor))


def _monotonic_ns():
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC)


class PublicProducerControl:
    """Close/reap this owner BEFORE the cohort and six-service fixture.

    The injected deadline is the whole fixture's original absolute 300s bound.
    A failed run may need a separate <=5s normal termination/reap cleanup; this
    never extends the acceptance deadline. Log size is monitored, not a disk quota.
    """
    def __init__(self, config, deadline_ns, *, popen=None, socketpair=None,
                 inspect=process_identity, details=process_details, groups=group_members,
                 uid=_process_uid, fd_link=_fd_link, boot=_boot_identity,
                 now_ns=_monotonic_ns):
        require(type(deadline_ns) is int and 0 < deadline_ns <= I64, "invalid fixture deadline")
        self.config, self.deadline = config, deadline_ns
        self._popen = subprocess.Popen if popen is None else popen
        self._socketpair = socket.socketpair if socketpair is None else socketpair
        self._inspect, self._details, self._groups = inspect, details, groups
        self._uid, self._fd_link, self._boot, self._now = uid, fd_link, boot, now_ns
        self.process = self.identity = self.controller = self.takeover = self.binding = None
        self.control = self.child_control = self.cohort = None
        self.log_fd = None
        self.log_close_failed = False
        self.log_path = config.root / "logs/public-producer.log"
        self._files = {}
        self.started = self.go_attempted = self.finish_attempted = self.closed = self.reaped = False
        self.eof = self.parent_retired = False
        self.evidence = {"scope": "PUBLIC transport only; actual AH acceptance is separate"}

    def _remaining(self, deadline):
        left = min(deadline, self.deadline) - self._now()
        require(left > 0, "producer control exceeded absolute fixture deadline")
        return left / SECOND

    def _check_log(self):
        if self.log_fd is None:
            return
        actual = os.fstat(self.log_fd)
        path = self.log_path.lstat()
        require((actual.st_dev, actual.st_ino) == (path.st_dev, path.st_ino) and
                actual.st_uid == os.geteuid() and actual.st_mode & 0o7777 == 0o600 and
                actual.st_nlink == 1 and actual.st_size <= LOG_LIMIT,
                "producer private log identity or size changed")
        self.evidence["log_bytes"] = actual.st_size

    def _attest(self, full=False):
        for path, (identity, pin, maximum) in self._files.items():
            require(file_identity(path) == identity, "producer pinned input metadata changed")
            if full:
                require(file_digest(path, maximum) == pin and file_identity(path) == identity,
                        "producer pinned input hash changed")

    def _prepare(self):
        c = self.config
        require(c.root.resolve(strict=True) == c.root and c.repository.resolve(strict=True) == c.repository,
                "producer root or repository is not canonical")
        for path in (c.root, c.root / "logs"):
            value = path.lstat()
            require(path.resolve(strict=True) == path and value.st_uid == os.geteuid() and
                    value.st_mode & 0o7777 == 0o700 and path.is_dir(), "producer log root is not private")
        paths = [(c.executable, c.artifact_pin, 512 * 1024 * 1024)]
        paths.extend((c.repository / rel, pin, 4 * 1024 * 1024) for rel, pin in c.source_pins.items())
        for path, pin, maximum in paths:
            require(path.resolve(strict=True) == path and path.is_file() and
                    (path == c.executable or path.is_relative_to(c.repository)), "unsafe producer pinned input")
            before = file_identity(path)
            require(file_digest(path, maximum) == pin and file_identity(path) == before,
                    "producer input hash differs")
            self._files[path] = (before, pin, maximum)
        with c.executable.open("rb") as stream:
            require(stream.read(4) == b"\x7fELF" and os.access(c.executable, os.X_OK),
                    "producer requires pinned executable ELF")
        self.log_fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                              os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        self._check_log()

    def _watch(self):
        self._check_log()
        self._attest()

    def _read_exact(self, size, deadline):
        raw = bytearray()
        while len(raw) < size:
            self._watch()
            self.control.settimeout(min(.1, self._remaining(deadline)))
            try:
                part = self.control.recv(size - len(raw))
            except (socket.timeout, BlockingIOError, InterruptedError):
                continue
            require(part, "producer control closed before complete frame")
            raw.extend(part)
        self._remaining(deadline)
        return bytes(raw)

    def _write_exact(self, raw, deadline):
        offset = 0
        while offset < len(raw):
            self._watch()
            self.control.settimeout(min(.1, self._remaining(deadline)))
            try:
                count = self.control.send(memoryview(raw)[offset:])
            except (socket.timeout, BlockingIOError, InterruptedError):
                continue
            require(count > 0, "producer control write closed")
            offset += count
        self._remaining(deadline)

    def _same_process(self, actual, expected):
        return (actual.pid, actual.birth, actual.parent, actual.group, actual.session) == \
            (expected.pid, expected.birth, expected.parent, expected.group, expected.session)

    def _verify_child(self):
        require(self.identity is not None, "producer birth is unverified; owner retained")
        actual = self._inspect(self.process.pid)
        details = self._details(self.process.pid)
        require(self._same_process(actual, self.identity) and actual.state != "Z" and
                self._uid(actual.pid) == os.geteuid() and
                details["command"] == self.command and
                details["executable"] == str(self.config.executable) and
                details["cwd"] == str(self.config.repository), "producer process identity changed")
        return actual

    def start(self, cohort, player):
        require(not self.started and not self.closed, "producer starts only once")
        self.started = True
        self._remaining(self.deadline)
        self._prepare()
        require(0 < self.deadline - self._now() <= 300 * SECOND, "fixture deadline exceeds original guard")
        self.cohort = cohort
        self.tcp_fd = cohort.handoff_fd(player)
        self.player = player
        self.control, self.child_control = self._socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        # Store all returned FD owners before configuration, Popen or /proc reads.
        child_fd = self.child_control.fileno()
        require(3 <= self.tcp_fd < (1 << 31) and 3 <= child_fd < (1 << 31) and
                self.tcp_fd != child_fd, "invalid inherited producer descriptors")
        self.command = (str(self.config.executable), "--socket-fd", str(self.tcp_fd),
                        "--control-fd", str(child_fd))
        environment = {name: os.environ[name] for name in ("PATH", "LANG", "LC_ALL", "TZ")
                       if name in os.environ}
        self._remaining(self.deadline)
        self.entered = self._now()
        self.process = self._popen(self.command, cwd=self.config.repository, env=environment,
            stdin=subprocess.DEVNULL, stdout=self.log_fd, stderr=self.log_fd,
            pass_fds=(self.tcp_fd, child_fd), close_fds=True, start_new_session=True)
        self.evidence["pid"] = self.process.pid
        control_link = self._fd_link(os.getpid(), child_fd)
        self.child_control.close()
        self.child_control = None
        self.identity = self._inspect(self.process.pid)
        require(self.identity.pid == self.process.pid and self.identity.parent == os.getpid() and
                self.identity.group == self.identity.session == self.process.pid,
                "producer is not the owned private child")
        self._verify_child()
        require(self._fd_link(self.process.pid, child_fd) == control_link,
                "child control descriptor differs")
        self.controller = self._inspect(os.getpid())
        self.boot = self._boot()
        tcp = cohort.players[player].peer.socket
        require(tcp.fileno() == self.tcp_fd and tcp.family == socket.AF_INET and
                tcp.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) == socket.SOCK_STREAM and
                tcp.getsockopt(socket.SOL_SOCKET, socket.SO_PROTOCOL) == socket.IPPROTO_TCP and
                tcp.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0,
                "inherited HOT transport is not established TCP")
        local, peer = tcp.getsockname(), tcp.getpeername()
        self.endpoint = Endpoint(int.from_bytes(socket.inet_aton(local[0]), "big"),
            int.from_bytes(socket.inet_aton(peer[0]), "big"), local[1], peer[1])
        require(self.endpoint.valid() and self._fd_link(self.process.pid, self.tcp_fd) ==
                self._fd_link(os.getpid(), self.tcp_fd), "child HOT descriptor differs")
        before = self.entered
        takeover = decode_takeover(self._read_exact(128, min(self.deadline, before + 5 * SECOND)))
        require((takeover.pid, takeover.birth, takeover.uid, takeover.parent_pid, takeover.parent_uid,
                 takeover.boot, takeover.endpoint) ==
                (self.process.pid, self.identity.birth, os.geteuid(), os.getpid(), os.geteuid(),
                 self.boot, self.endpoint) and before <= takeover.monotonic_ns <= self._now(),
                "TAKEOVER does not attest the actual child and socket")
        self._verify_child()
        self._attest()
        self.takeover = takeover
        cohort.retire_hot_duplicate()
        self.parent_retired = True
        self.evidence.update(birth=self.identity.birth, takeover=True, parent_duplicate_closed=True)
        return takeover

    def send_go(self, normal_reply, lobby, room):
        require(self.takeover is not None and self.parent_retired and not self.go_attempted and
                not self.closed, "producer GO is not available")
        self._watch()
        # Only an actual bound NORMAL reply supplies all four clock boundaries.
        require(isinstance(normal_reply, bytes) and len(normal_reply) == 208 and
                normal_reply[:8] == b"NACKCTL1" and normal_reply[8:10] == b"\x00\x01" and
                normal_reply[10] in (1, 2) and not any(normal_reply[11:16]) and
                normal_reply[16:32] == self.config.nonce and normal_reply[32:64] == self.config.source_pin and
                struct.unpack_from("!QQIIQ", normal_reply, 64) ==
                (lobby.pid, lobby.birth, 1000, 1200, 50_000_000), "NORMAL reply binding differs")
        flags = struct.unpack_from("!I", normal_reply, 96)[0]
        expected, seen, missing, warm_rooms, collector, lifecycle, observer = struct.unpack_from("!7Q", normal_reply, 104)
        warm, start, end, tail = struct.unpack_from("!4Q", normal_reply, 160)
        require(not any(normal_reply[100:104]) and not any(normal_reply[192:]) and flags <= 63 and
                flags & 7 == 7 and not flags & 24 and expected == 1_200_000 and seen <= expected and
                missing == expected - seen and warm_rooms == 1000 and not (collector or lifecycle or observer) and
                0 <= warm <= I64 - 100 * SECOND and start == warm + 10 * SECOND and
                end == start + 60 * SECOND and tail == end + 30 * SECOND and tail <= self.deadline,
                "NORMAL original schedule is not usable")
        actual_lobby = self._inspect(lobby.pid)
        require(self._same_process(actual_lobby, lobby) and
                actual_lobby.state != "Z" and self._uid(lobby.pid) == os.geteuid(),
                "Lobby lifetime changed before GO")
        self._verify_child()
        controller = self._inspect(os.getpid())
        require(self._same_process(controller, self.controller) and self._boot() == self.boot,
                "controller clock lifetime changed before GO")
        players = room.snapshot["players"]
        members = tuple((p, players[p]["session"], players[p]["epoch"]) for p in players)
        require(tuple(players) == tuple(sorted(players)) and len(members) == 2 and
                members[0][0] == self.player and tuple(players) == room.members and
                room.snapshot["room"] == room.room and room.snapshot["incarnation"] == room.incarnation,
                "GO needs the actual canonical HOT member0 room")
        value = GoBinding(self.config.nonce, self.config.source_pin, self.boot,
            os.getpid(), controller.birth, lobby.pid, lobby.birth, self.process.pid, self.identity.birth,
            start, end, self.endpoint, room.room, room.incarnation, members, room.snapshot["limit"])
        raw = encode_go(value)
        require(0 < start - self._now() <= 10 * SECOND, "GO is late or rebased")
        self.go_attempted = True  # A partial write never permits a second GO.
        self.binding = value
        self._write_exact(raw, start)
        return value

    def _prove_exit(self):
        require(self.process is not None and self.process.poll() is not None and self.identity is not None,
                "producer physical exit is unproven")
        self.process.wait(timeout=0)
        try:
            current = self._inspect(self.process.pid)
        except (FileNotFoundError, ProcessLookupError):
            current = None
        require(current is None or current.birth != self.identity.birth,
                "producer original PID birth remains")
        require(not self._groups(self.identity), "producer group/session still has owners")
        self.reaped = True
        self.evidence.update(reaped=True, original_birth_gone=True, group_gone=True)

    def _close_controls(self):
        failures = False
        for name in ("child_control", "control"):
            value = getattr(self, name)
            if value is not None:
                try:
                    value.close()
                    setattr(self, name, None)
                except OSError:
                    failures = True
        require(not failures, "producer control close incomplete; owners retained")

    def _close_log(self):
        descriptor, self.log_fd = self.log_fd, None
        if descriptor is not None:
            try:
                # Linux may release this FD even when close reports an error.
                # Exchange first; never retry a raw integer that may be reused.
                os.close(descriptor)
            except OSError:
                self.log_close_failed = True
                self.evidence["log_close_failed"] = True
                raise

    def finish(self):
        require(self.binding is not None and not self.closed, "producer has no single GO to finish")
        require(not self.finish_attempted, "producer RESULT may be consumed only once")
        self.finish_attempted = True
        raw = self._read_exact(8192, self.deadline)
        result = decode_result(raw, self.binding)
        received = self._now()
        require(all(not sample[0] or sample[3] <= received for sample in result.samples) and
                (not result.transport_complete or received >= self.binding.end_ns),
                "RESULT claims future transport evidence")
        while True:
            self._watch()
            self.control.settimeout(min(.1, self._remaining(self.deadline)))
            try:
                extra = self.control.recv(1)
            except (socket.timeout, BlockingIOError, InterruptedError):
                continue
            require(not extra, "producer sent bytes after fixed RESULT")
            self.eof = True
            break
        while True:
            self._watch()
            try:
                code = self.process.wait(timeout=min(.1, self._remaining(self.deadline)))
                break
            except subprocess.TimeoutExpired:
                continue
        self._remaining(self.deadline)
        self._prove_exit()
        require(code == (0 if result.transport_complete else 1), "producer exit contradicts RESULT")
        self._attest(full=True)  # Full hashes happen after measurement and physical child join.
        self._remaining(self.deadline)
        self._check_log()
        self._close_controls()
        self._close_log()
        self.closed = True
        self.evidence.update(control_eof=True, returncode=code)
        return result

    def close(self):
        """Normal cleanup; uncertain identity never authorizes a signal or fixture stop."""
        if self.closed:
            return
        failures = ["producer log close previously failed"] if self.log_close_failed else []
        try:
            self._close_controls()
        except Exception:
            failures.append("producer control close incomplete; owners retained")
        try:
            if self.process is not None:
                if self.process.poll() is None:
                    self._verify_child()
                    # Only this Popen child; no process-group or service signals.
                    self.process.send_signal(signal.SIGTERM)
                self.process.wait(timeout=5)
                self._prove_exit()
        except Exception:
            failures.append("producer normal cleanup incomplete; owner retained")
        try:
            self._close_log()
        except OSError:
            failures.append("producer log close incomplete; owner retained")
        require(not failures, "; ".join(failures))
        self.closed = True

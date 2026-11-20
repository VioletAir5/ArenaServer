"""Own the exact signed public cohort; no database writes or fault actions.

The caller supplies the already prepared fixture's 2002 seed accounts. Every
login, ticket, Ready and status request goes through the real public TCP port.
This module makes no AH offer, latency, memory or whole-run acceptance claim.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
import socket
import math
import struct
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT / "tests/auth", ROOT / "tests/room", ROOT / "tests/gateway/net"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
from JourneyProtocol import Bot
from OnlinePresenceIntegrationTest import parse, scalar, text
from RoomIntegrationTest import unsigned_field
from MessageDispatchIntegrationTest import envelope
from WebSocketIntegrationTest import packet

PLAYERS = 2002
ROOMS = 1001
RETRYABLE_SETUP_ROUTES = {44: "match_status", 54: "ready", 56: "room_status"}
SETUP_TIMEOUT_CODE = 1004
SETUP_TIMEOUT_RETRIES = 2
SETUP_READY_TIMEOUT_RETRIES = 7
SETUP_STATUS_INTERVAL_SECONDS = .05
SETUP_ERROR_DRAIN_SECONDS = .1


class CohortError(RuntimeError):
    """A fixed diagnostic; never includes password, token or account text."""


class PublicSetupTimeout(CohortError):
    """A correlated, complete server timeout on a repeatable setup request."""


def require(value, message):
    if not value:
        raise CohortError(message)


class PublicPeer(Bot):
    """Serialize setup/Ping IO; register ownership before configuring a socket."""
    def __init__(self, port, register, *, connect=socket.create_connection):
        self.ws, self.request_id, self.closed = False, 0, False
        self.socket = None
        self.lock = threading.RLock()
        self.initialized = False
        self.handed_off = False
        register(self)
        self.socket = connect(("127.0.0.1", port), 1)
        self.socket.settimeout(1)
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.initialized = True

    def rpc(self, message, payload, response_msg=None, error=None):
        with self.lock:
            require(not self.closed and self.initialized and not self.handed_off,
                    "public peer is not available")
            # The service keeps its one-second budget. Allow the
            # repeatable setup commands time to read the correlated frame
            # after the service has selected its result.
            deadline = time.monotonic() + 1
            repeatable = error is None and message in RETRYABLE_SETUP_ROUTES
            read_deadline = deadline + SETUP_ERROR_DRAIN_SECONDS if repeatable else deadline
            self.request_id += 1
            outgoing = packet(envelope(message, self.request_id, message, payload))

            def remaining(until):
                value = until - time.monotonic()
                require(value > 0, "public setup exchange exceeded 1s")
                self.socket.settimeout(value)

            def read_exact(size):
                data = bytearray()
                while len(data) < size:
                    remaining(read_deadline)
                    part = self.socket.recv(size - len(data))
                    require(part, "public setup connection closed")
                    data.extend(part)
                return bytes(data)

            remaining(deadline)
            self.socket.sendall(outgoing)
            prefix = read_exact(15)
            magic, length, kind, wire_id, version = struct.unpack("!IIHIB", prefix)
            # Existing packet() setup helper uses wire ID7; Envelope IDs vary.
            require((magic, kind, wire_id, version) == (0x4152454E, 2, 7, 1)
                    and 7 <= length <= 65536, "invalid public setup response frame")
            reply = parse(read_exact(length - 7))
            received = time.monotonic()
            require(received <= read_deadline and scalar(reply, 1) == self.request_id,
                    "public setup response deadline or correlation failed")
            if error is not None:
                require(scalar(reply, 4) == 14 and
                        scalar(parse(scalar(reply, 14)), 1) == error,
                        "unexpected public setup error")
                return None
            if repeatable and scalar(reply, 4) == 14:
                if scalar(parse(scalar(reply, 14)), 1) == SETUP_TIMEOUT_CODE:
                    raise PublicSetupTimeout("public repeatable setup request timed out")
            require(scalar(reply, 4) == response_msg, "public setup route rejected request")
            return scalar(reply, response_msg)

    def ping_if_idle(self, nonce):
        if not self.lock.acquire(blocking=False):
            return
        try:
            if self.initialized and not self.closed and not self.handed_off:
                raw = self.rpc(12, unsigned_field(1, nonce), 13)
                require(scalar(parse(raw), 1) == nonce, "public Ping correlation failed")
        finally:
            self.lock.release()

    def close(self):
        with self.lock:
            self.closed = True
            if self.socket is not None:
                # Closing a duplicate never shuts down an inherited child FD.
                # Keep ownership visible if close raises and needs diagnosis.
                self.socket.close()
                self.socket = None


@dataclass(frozen=True)
class SignedPlayer:
    player: int
    session: int
    epoch: int
    token: bytes = field(repr=False)
    peer: object = field(repr=False)


@dataclass(frozen=True)
class PlayingRoom:
    room: int
    incarnation: int
    match: int
    members: tuple
    snapshot: dict


class PublicCohort:
    """One lifetime, <=32 workers per setup stage and <=8 Ping workers.

    Idle Pings begin during bootstrap and continue after it, avoiding the
    existing 60s public idle timeout without changing the server lease. A
    peer's lock prevents maintenance from racing setup or FD handoff. Failed
    setup stops queued work, joins workers and closes all registered peers.
    """
    def __init__(self, seed, port, *, peer_factory=PublicPeer, workers=32,
                 playing_workers=None, match_join_slots=None,
                 monotonic=time.monotonic, deadline_monotonic=None):
        accounts = tuple(seed.accounts)
        require(len(accounts) == PLAYERS and len({x.player_id for x in accounts}) == PLAYERS
                and len({x.account_name for x in accounts}) == PLAYERS,
                "public cohort needs exactly 2002 unique seed accounts")
        require(all(type(x.player_id) is int and x.player_id > 0 and
                    isinstance(x.account_name, str) and x.account_name for x in accounts),
                "invalid seed identity")
        require(isinstance(seed.password, str) and 1 <= len(seed.password.encode()) <= 256,
                "invalid private seed credential")
        playing_workers = workers if playing_workers is None else playing_workers
        match_join_slots = playing_workers if match_join_slots is None else match_join_slots
        require(type(playing_workers) is int and 1 <= playing_workers <= 32 and
                type(match_join_slots) is int and 1 <= match_join_slots <= playing_workers,
                "invalid public Playing or match join bounds")
        require(type(port) is int and 0 < port <= 65535 and type(workers) is int
                and 1 <= workers <= 32, "invalid public setup bounds")
        require(deadline_monotonic is None or
                (type(deadline_monotonic) in (int, float) and math.isfinite(deadline_monotonic)
                 and deadline_monotonic > monotonic()), "invalid original cohort deadline")
        self.deadline = deadline_monotonic
        self.accounts, self.password, self.port = accounts, seed.password, port
        self.factory, self.workers, self.now = peer_factory, workers, monotonic
        self.playing_workers, self.match_join_slots = playing_workers, match_join_slots
        self._join_slots = threading.BoundedSemaphore(match_join_slots)
        self.peers, self.players, self.rooms = {}, {}, ()
        self._mutex = threading.Lock()
        self._stop = threading.Event()
        self._maintenance = None
        self._failure = None
        self._setup_retries = dict.fromkeys(RETRYABLE_SETUP_ROUTES.values(), 0)
        self._reconciled_ready = 0
        self.setup_failure = None
        self._hot = None
        self._started = self.ready = self.closed = False

    def _check(self):
        require(self.deadline is None or self.now() < self.deadline,
                "public cohort exceeded original fixture deadline")
        require(not self._stop.is_set() and self._failure is None,
                "public cohort stopped or maintenance failed")

    def _register(self, index, peer):
        with self._mutex:
            require(index not in self.peers, "duplicate public peer owner")
            self.peers[index] = peer

    def _maintain(self):
        cursor = 0
        try:
            with ThreadPoolExecutor(max_workers=8, thread_name_prefix="d35-ping") as pool:
                while not self._stop.wait(.25):
                    with self._mutex:
                        eligible = tuple(peer for _, peer in sorted(self.peers.items())
                                         if peer is not self._hot)
                    if not eligible:
                        continue
                    selected = [eligible[(cursor + i) % len(eligible)]
                                for i in range(min(32, len(eligible)))]
                    cursor = (cursor + len(selected)) % len(eligible)
                    pending = [pool.submit(peer.ping_if_idle, cursor + i + 1)
                               for i, peer in enumerate(selected)]
                    for future in pending:
                        future.result()
        except Exception:
            self._failure = "public Ping failed"
            self._stop.set()

    def _login(self, index):
        self._check()
        account = self.accounts[index]
        peer = self.factory(self.port, lambda value: self._register(index, value))
        with self._mutex:
            require(self.peers.get(index) is peer, "public factory omitted early ownership")
        # The old Bot.login hardcodes test-password; use the fixture credential.
        raw = peer.rpc(10, text(1, account.account_name.encode()) +
                       text(2, self.password.encode()), 11)
        grant = parse(raw)
        player, session, epoch = scalar(grant, 4), scalar(grant, 6), scalar(grant, 5)
        token = scalar(grant, 2)
        require(scalar(grant, 1) == 1 and player == account.player_id and
                type(session) is int and session > 0 and type(epoch) is int and epoch > 0
                and isinstance(token, bytes) and 0 < len(token) <= 16384
                and scalar(grant, 7) == 0 and not scalar(grant, 8),
                "public signed login identity differs from seed")
        return SignedPlayer(player, session, epoch, token, peer)

    def _match_join(self, signed, deadline):
        # The original match deadline includes admission waiting. This permit
        # covers only the public join RPC, not assignment, Ready or status IO.
        while True:
            self._check()
            remaining = deadline - self.now()
            require(remaining > 0, "public ticket assignment exceeded 9s")
            if self._join_slots.acquire(timeout=min(.05, remaining)):
                break
        try:
            self._check()
            require(self.now() < deadline, "public ticket assignment exceeded 9s")
            return signed.peer.match_join(signed.player)
        finally:
            self._join_slots.release()

    @property
    def setup_retries(self):
        with self._mutex:
            return dict(self._setup_retries)

    @property
    def reconciled_ready(self):
        with self._mutex:
            return self._reconciled_ready

    def _repeatable_setup(self, deadline, operation, action, *args,
                          retries=SETUP_TIMEOUT_RETRIES):
        for attempt in range(retries + 1):
            self._check()
            require(self.now() < deadline, "public repeatable setup budget expired")
            if attempt:
                with self._mutex:
                    self._setup_retries[operation] += 1
            try:
                return action(*args)
            except PublicSetupTimeout as timeout:
                if attempt == retries:
                    timeout.operation = getattr(timeout, "operation", operation)
                    raise

    def _ready_or_confirm(self, deadline, signed, state):
        try:
            return signed.peer.ready(state, signed.player)
        except PublicSetupTimeout:
            # A timeout can race with durable acceptance. Read the same
            # membership before submitting another Ready=true.
            current = self._repeatable_setup(deadline, "room_status", signed.peer.status)
            original, visible = state["snapshot"], current["snapshot"]
            member = current["members"].get(signed.player)
            require((visible["room"], visible["incarnation"], current["match"]) ==
                    (original["room"], original["incarnation"], state["match"]) and
                    member is not None and member["session"] == signed.session and
                    member["epoch"] == original["players"][signed.player]["epoch"],
                    "public Ready reconciliation identity differs")
            if not member["ready"]:
                raise
            with self._mutex:
                self._reconciled_ready += 1
            return current

    def _playing(self, signed):
        self._check()
        deadline = self.now() + 9
        ticket = self._match_join(signed, deadline)
        require(self.now() < deadline, "public ticket assignment exceeded 9s")
        ticket_id = scalar(ticket, 2)
        require(type(ticket_id) is int and ticket_id > 0,
                "public match join returned no ticket")
        # Queue/match and Ready/Playing each retain a finite original 9s wait.
        while scalar(ticket, 4) != 3:
            self._check()
            require(self.now() < deadline, "public ticket assignment exceeded 9s")
            require(scalar(ticket, 4) in (1, 2), "public ticket ended without assignment")
            self._stop.wait(SETUP_STATUS_INTERVAL_SECONDS)
            ticket = self._repeatable_setup(
                deadline, "match_status", signed.peer.match_status, ticket_id)
            require(self.now() < deadline, "public ticket assignment exceeded 9s")
        room, match = scalar(ticket, 13), scalar(ticket, 9)
        require(room > 0 and match > 0 and scalar(ticket, 1) == signed.player,
                "public assigned ticket identity mismatch")
        state = self._repeatable_setup(deadline, "room_status", signed.peer.status)
        require(state["snapshot"]["room"] == room and state["match"] == match,
                "public ticket and room disagree")
        deadline = self.now() + 9
        # Repeating Ready=true with the original incarnation and member epoch
        # sets the same flag. A transport timeout has no matching response and
        # propagates without sending another request on that stream.
        self._repeatable_setup(deadline, "ready", self._ready_or_confirm,
                               deadline, signed, state, retries=SETUP_READY_TIMEOUT_RETRIES)
        require(self.now() < deadline, "public Ready/Playing exceeded 9s")
        while True:
            self._check()
            require(self.now() < deadline, "public Ready/Playing exceeded 9s")
            state = self._repeatable_setup(deadline, "room_status", signed.peer.status)
            require(self.now() < deadline, "public Ready/Playing exceeded 9s")
            if state["phase"] == 3:
                break
            require(state["phase"] in (1, 2), "public room ended before Playing")
            self._stop.wait(SETUP_STATUS_INTERVAL_SECONDS)
        snapshot = state["snapshot"]
        require(snapshot["room"] == room and state["match"] == match and
                snapshot["incarnation"] > 0 and len(snapshot["players"]) == 2 and
                signed.player in snapshot["players"] and
                set(state["members"]) == set(snapshot["players"]),
                "public Playing roster is not an exact two-player match")
        for player, member in snapshot["players"].items():
            live = state["members"][player]
            require(member["session"] == live["session"] and member["epoch"] == live["epoch"]
                    and live["ready"] and live["presence"] == 1 and member["seq"] == 0,
                    "public Playing membership or initial sequence mismatch")
        return PlayingRoom(room, snapshot["incarnation"], match,
                           tuple(snapshot["players"]), snapshot)

    def start(self):
        require(not self._started and not self.closed, "public cohort starts only once")
        self._started = True
        try:
            self._maintenance = threading.Thread(target=self._maintain, name="d35-ping-owner")
            self._maintenance.start()
            with ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="d35-login") as pool:
                futures = [pool.submit(self._login, index) for index in range(PLAYERS)]
                try:
                    signed = tuple(future.result() for future in futures)
                except BaseException:
                    self._stop.set()
                    for future in futures:
                        future.cancel()
                    raise
            self.players = {player.player: player for player in signed}
            require(len(self.players) == PLAYERS and len({p.session for p in signed}) == PLAYERS,
                    "public cohort reused a player or session")
            descriptors = [p.peer.socket.fileno() for p in signed]
            require(len(set(descriptors)) == PLAYERS and min(descriptors) >= 0,
                    "public cohort reused or closed a transport")
            with ThreadPoolExecutor(max_workers=self.playing_workers, thread_name_prefix="d35-ready") as pool:
                futures = [pool.submit(self._playing, player) for player in signed]
                try:
                    observations = tuple(future.result() for future in futures)
                except BaseException:
                    self._stop.set()
                    for future in futures:
                        future.cancel()
                    raise
            rooms = {}
            for observation in observations:
                key = observation.room
                previous = rooms.setdefault(key, observation)
                require((previous.incarnation, previous.match, previous.members) ==
                        (observation.incarnation, observation.match, observation.members),
                        "public members observed different room allocations")
            require(len(rooms) == ROOMS and sum(len(r.members) for r in rooms.values()) == PLAYERS
                    and len({r.match for r in rooms.values()}) == ROOMS
                    and {p for r in rooms.values() for p in r.members} == set(self.players),
                    "public cohort did not form exactly 1001 disjoint rooms")
            for room in rooms.values():
                for player in room.members:
                    require(room.snapshot["players"][player]["session"] == self.players[player].session,
                            "public room contains a different signed session")
            self._check()
            self.rooms = tuple(rooms[key] for key in sorted(rooms))
            self.ready = True
            return self.rooms
        except BaseException as failure:
            # CohortError messages are fixed checks, and external exception
            # messages may contain private fixture values.
            self.setup_failure = {"kind": type(failure).__name__}
            if type(failure) in (CohortError, PublicSetupTimeout):
                self.setup_failure["check"] = str(failure)
            if isinstance(failure, PublicSetupTimeout) and hasattr(failure, "operation"):
                self.setup_failure["operation"] = failure.operation
            if self._failure is not None:
                self.setup_failure["maintenance_kind"] = type(self._failure).__name__
            self.close()
            if not isinstance(failure, Exception):
                raise
            raise CohortError("public cohort setup failed; owners closed") from None

    def handoff_fd(self, player):
        """Stop parent IO before pass_fds; do not close until child takeover ACK."""
        self._check()
        require(self.ready and not self.closed and self._hot is None
                and player in self.players, "public HOT handoff is not available")
        peer = self.players[player].peer
        with peer.lock:
            with self._mutex:
                self._hot = peer
            require(not peer.closed and peer.initialized, "public HOT socket is closed")
            # Already queued maintenance tasks also see this fence under lock.
            peer.handed_off = True
            return peer.socket.fileno()

    def retire_hot_duplicate(self):
        """Caller has observed actual child takeover; no shutdown or reconnect."""
        require(self._hot is not None and not self._hot.closed,
                "public HOT duplicate is not pending handoff")
        self._hot.close()

    def close(self):
        if self.closed:
            return
        self._stop.set()
        failed = False
        if self._maintenance is not None and self._maintenance.ident is not None:
            try:
                self._maintenance.join(timeout=6)
                failed = self._maintenance.is_alive()
            except Exception:
                failed = True
        for peer in tuple(self.peers.values()):
            try:
                peer.close()
            except Exception:
                failed = True
        self.closed = not failed
        require(not failed, "public cohort cleanup incomplete; owners retained")

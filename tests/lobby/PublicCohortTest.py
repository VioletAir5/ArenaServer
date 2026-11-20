"""Pure lifecycle/identity tests; all process and real socket creation denied."""
from types import SimpleNamespace
import socket
import subprocess
import threading
import unittest
from unittest.mock import patch

from PublicCohort import (CohortError, PublicCohort, PublicPeer, PublicSetupTimeout, SignedPlayer,
                          PLAYERS, require)
from OnlinePresenceIntegrationTest import parse, scalar, text
from RoomIntegrationTest import unsigned_field
from MessageDispatchIntegrationTest import envelope
from WebSocketIntegrationTest import packet


def seed():
    return SimpleNamespace(accounts=tuple(SimpleNamespace(player_id=i,
        account_name="seed-" + str(i)) for i in range(1, PLAYERS + 1)),
        password="private-fixture-password")


class FakeSocket:
    def __init__(self, descriptor=99, fail_config=False):
        self.descriptor, self.closes = descriptor, 0
        self.fail_config = fail_config
        self.incoming = bytearray()
        self.sent, self.timeouts = [], []

    def fileno(self):
        return self.descriptor if not self.closes else -1

    def settimeout(self, value):
        self.timeouts.append(value)
        if self.fail_config:
            raise OSError("test configuration failure")

    def setsockopt(self, *args):
        pass

    def sendall(self, data):
        self.sent.append(bytes(data))

    def recv(self, size):
        value = self.incoming[:min(size, 1)]
        del self.incoming[:len(value)]
        return value

    def close(self):
        self.closes += 1

    def shutdown(self, *args):
        raise AssertionError("duplicate close must never shutdown")


class FakePeer:
    def __init__(self, owner, register):
        self.owner = owner
        self.lock = threading.RLock()
        self.closed = self.handed_off = False
        self.initialized = True
        self.player = 0
        self.close_count = self.pings = 0
        self.socket = FakeSocket(10000 + len(owner.created))
        owner.created.append(self)
        register(self)

    def rpc(self, message, payload, response):
        require(message == 10 and response == 11, "unexpected fake setup message")
        fields = parse(payload)
        self.player = int(scalar(fields, 1).decode().split("-")[1])
        require(scalar(fields, 2) == self.owner.credential.encode(), "wrong fixture password")
        player = self.player + (1 if self.player == self.owner.wrong_player else 0)
        return unsigned_field(1, 1) + text(2, b"signed-test-token") + \
            unsigned_field(4, player) + unsigned_field(5, 20000 + self.player) + \
            unsigned_field(6, 30000 + self.player)

    def ticket(self):
        other = self.player + 1 if self.player & 1 else self.player - 1
        assigned = other in self.owner.joined
        return {1: [self.player], 2: [self.player * 10], 4: [3 if assigned else 1],
                9: [1000 + (self.player - 1) // 2],
                13: [2000 + (self.player - 1) // 2]}

    def match_join(self, key):
        with self.owner.mutex:
            require(key == self.player, "wrong fake join key")
            self.owner.joined.add(self.player)
            return self.ticket()

    def match_status(self, ticket):
        with self.owner.mutex:
            require(ticket == self.player * 10, "wrong fake ticket")
            return self.ticket()

    def status(self):
        with self.owner.mutex:
            first = (self.player - 1) // 2 * 2 + 1
            members = (first, first + 1)
            playing = all(p in self.owner.ready for p in members)
            return dict(phase=3 if playing else 2, match=1000 + (first - 1) // 2,
                snapshot=dict(room=2000 + (first - 1) // 2, incarnation=first + 99,
                    players={p: dict(session=30000 + p, epoch=40000 + p, seq=0)
                             for p in members}),
                members={p: dict(session=30000 + p, epoch=40000 + p,
                                ready=p in self.owner.ready, presence=1) for p in members})

    def ready(self, state, player):
        with self.owner.mutex:
            require(player == self.player, "wrong fake Ready player")
            if not self.owner.never_ready:
                self.owner.ready.add(player)
        return self.status()

    def ping_if_idle(self, nonce):
        with self.lock:
            if not self.closed and not self.handed_off:
                self.pings += 1

    def close(self):
        with self.lock:
            if not self.closed:
                self.close_count += 1
                self.closed = True
                self.socket.close()


class Factory:
    def __init__(self, wrong_player=None, never_ready=False):
        self.created, self.joined, self.ready = [], set(), set()
        self.mutex = threading.Lock()
        self.wrong_player, self.never_ready = wrong_player, never_ready
        self.credential = seed().password

    def __call__(self, port, register):
        require(port == 12345, "unexpected public port")
        # Creation and early registration are atomic in this pure model.
        with self.mutex:
            return FakePeer(self, register)


class PublicCohortTests(unittest.TestCase):
    def setUp(self):
        self.denied_socket = patch.object(socket, "socket", side_effect=AssertionError("real socket denied"))
        self.denied_process = patch.object(subprocess, "Popen", side_effect=AssertionError("process denied"))
        self.denied_socket.start()
        self.denied_process.start()

    def tearDown(self):
        self.denied_process.stop()
        self.denied_socket.stop()

    def test_actual_peer_fragmented_login_keeps_immutable_token_and_proto3_defaults(self):
        transport = FakeSocket()
        grant = (unsigned_field(1, 1) + text(2, b"signed-fixture-token") +
                 unsigned_field(4, 1) + unsigned_field(5, 20001) + unsigned_field(6, 30001))
        transport.incoming.extend(packet(envelope(11, 1, 11, grant), 2))
        def factory(port, register):
            return PublicPeer(port, register, connect=lambda *_args, **_kwargs: transport)
        cohort = PublicCohort(seed(), 12345, peer_factory=factory)
        signed = cohort._login(0)
        self.assertEqual((signed.player, signed.epoch, signed.session), (1, 20001, 30001))
        self.assertIs(type(signed.token), bytes)
        self.assertEqual(signed.token, b"signed-fixture-token")
        cohort.close()
        self.assertEqual(transport.closes, 1)

    def test_correlated_setup_timeout_retries_without_altering_the_request_body(self):
        for operation, route in (("match_status", 44), ("ready", 54), ("room_status", 56)):
            with self.subTest(operation=operation):
                clock = [0.0]

                class TimeoutAtBudgetBoundary(FakeSocket):
                    def sendall(self, data):
                        super().sendall(data)
                        if len(self.sent) in (1, 3):
                            clock[0] += 1.02

                transport = TimeoutAtBudgetBoundary()
                encoded_timeout = unsigned_field(1, 1004)
                transport.incoming.extend(packet(envelope(14, 1, 14, encoded_timeout), 2))
                transport.incoming.extend(packet(envelope(route + 1, 2, route + 1, b"result"), 2))
                transport.incoming.extend(packet(envelope(route + 1, 3, route + 1, b"late result"), 2))
                cohort = PublicCohort(seed(), 12345, monotonic=lambda: clock[0])
                peer = PublicPeer(12345, lambda value: cohort._register(0, value),
                                  connect=lambda *_args: transport)
                try:
                    with patch("PublicCohort.time.monotonic", side_effect=lambda: clock[0]):
                        self.assertEqual(cohort._repeatable_setup(
                            cohort.now() + 9, operation, peer.rpc, route, b"unchanged", route + 1),
                            b"result")
                    self.assertEqual(len(transport.sent), 2)
                    self.assertEqual(cohort.setup_retries[operation], 1)
                    first, second = (parse(encoded[15:]) for encoded in transport.sent)
                    self.assertEqual((scalar(first, 1), scalar(second, 1)), (1, 2))
                    self.assertEqual(scalar(first, route), scalar(second, route))
                    with patch("PublicCohort.time.monotonic", side_effect=lambda: clock[0]):
                        self.assertEqual(cohort._repeatable_setup(
                            cohort.now() + 9, operation, peer.rpc, route, b"next", route + 1),
                            b"late result")
                    self.assertEqual(len(transport.sent), 3)
                    self.assertEqual(cohort.setup_retries[operation], 1)
                finally:
                    cohort.close()

    def test_staging_defaults_keep_legacy_worker_limits_and_validate_new_bounds(self):
        for workers in (1, 4, 32):
            cohort = PublicCohort(seed(), 12345, workers=workers)
            self.assertEqual((cohort.workers, cohort.playing_workers, cohort.match_join_slots),
                             (workers, workers, workers))
            cohort.close()
        for options in (dict(playing_workers=0), dict(playing_workers=33),
                        dict(playing_workers=True), dict(match_join_slots=0),
                        dict(match_join_slots=True), dict(match_join_slots=33),
                        dict(playing_workers=4, match_join_slots=5)):
            with self.subTest(options=options), self.assertRaises(CohortError):
                PublicCohort(seed(), 12345, **options)

    def test_split_pools_limit_join_to_two_while_ready_exceeds_four(self):
        join_release, ready_release = threading.Event(), threading.Event()
        two_joins, eight_ready = threading.Event(), threading.Event()
        counters = dict(join=0, join_peak=0, ready=0, ready_peak=0, joined=0)
        counter_lock = threading.Lock()

        class StagedFactory(Factory):
            def __call__(self, port, register):
                peer = super().__call__(port, register)
                original_join, original_ready = peer.match_join, peer.ready

                def join(key):
                    with counter_lock:
                        counters["join"] += 1
                        counters["joined"] += 1
                        counters["join_peak"] = max(counters["join_peak"], counters["join"])
                        if counters["join"] == 2:
                            two_joins.set()
                    try:
                        require(join_release.wait(3), "pure join gate timed out")
                        return original_join(key)
                    finally:
                        with counter_lock:
                            counters["join"] -= 1

                def ready(state, player):
                    with counter_lock:
                        counters["ready"] += 1
                        counters["ready_peak"] = max(counters["ready_peak"], counters["ready"])
                        if counters["ready"] >= 8:
                            eight_ready.set()
                    try:
                        require(ready_release.wait(3), "pure Ready gate timed out")
                        return original_ready(state, player)
                    finally:
                        with counter_lock:
                            counters["ready"] -= 1

                peer.match_join, peer.ready = join, ready
                return peer

        factory = StagedFactory()
        cohort = PublicCohort(seed(), 12345, peer_factory=factory, workers=4,
                              playing_workers=32, match_join_slots=2)
        result = {}
        def start():
            try:
                result["rooms"] = cohort.start()
            except BaseException as error:
                result["error"] = error
        owner = threading.Thread(target=start, name="pure-staged-cohort")
        owner.start()
        try:
            self.assertTrue(two_joins.wait(3))
            with counter_lock:
                self.assertEqual(counters["join"], 2)
                self.assertEqual(counters["join_peak"], 2)
            join_release.set()
            self.assertTrue(eight_ready.wait(3))
            with counter_lock:
                self.assertGreaterEqual(counters["ready_peak"], 8)
                self.assertLessEqual(counters["join_peak"], 2)
        finally:
            join_release.set()
            ready_release.set()
            owner.join(timeout=10)
            if owner.is_alive():
                cohort._stop.set()
                owner.join(timeout=2)
            self.assertFalse(owner.is_alive())
            cohort.close()
        self.assertNotIn("error", result)
        self.assertEqual(len(result["rooms"]), 1001)
        self.assertEqual(counters["joined"], 2002)
        self.assertEqual((counters["join"], counters["ready"]), (0, 0))
        self.assertEqual(len(cohort.players), 2002)
        self.assertTrue(all(peer.close_count == 1 for peer in factory.created))
        self.assertFalse(cohort._maintenance.is_alive())

    def test_join_permit_wait_observes_original_stage_global_and_cancel_fences(self):
        for reason, expected in (("stage", "assignment exceeded 9s"),
                                 ("global", "original fixture deadline"),
                                 ("cancel", "cohort stopped")):
            with self.subTest(reason=reason):
                now = [0.0]
                factory = Factory()
                cohort = PublicCohort(seed(), 12345, peer_factory=factory, workers=4,
                    playing_workers=32, match_join_slots=2, monotonic=lambda: now[0],
                    deadline_monotonic=300.0)
                signed = cohort._login(0)
                self.assertTrue(cohort._join_slots.acquire(blocking=False))
                self.assertTrue(cohort._join_slots.acquire(blocking=False))
                waiting = threading.Event()
                acquire = cohort._join_slots.acquire
                outcome = {}
                def blocked(*args, **kwargs):
                    waiting.set()
                    return acquire(*args, **kwargs)
                def play():
                    try:
                        cohort._playing(signed)
                    except BaseException as error:
                        outcome["error"] = error
                with patch.object(signed.peer, "match_join", side_effect=AssertionError("IO after fence")), \
                     patch.object(cohort._join_slots, "acquire", side_effect=blocked):
                    owner = threading.Thread(target=play, name="pure-join-waiter")
                    owner.start()
                    try:
                        self.assertTrue(waiting.wait(2))
                        if reason == "stage":
                            now[0] = 9.0
                        elif reason == "global":
                            now[0] = 300.0
                        else:
                            cohort._stop.set()
                        owner.join(timeout=2)
                        self.assertFalse(owner.is_alive())
                    finally:
                        cohort._stop.set()
                        owner.join(timeout=2)
                self.assertIsInstance(outcome.get("error"), CohortError)
                self.assertIn(expected, str(outcome["error"]))
                # A waiter never borrowed a permit and must not refund another owner.
                self.assertFalse(acquire(blocking=False))
                cohort._join_slots.release()
                cohort._join_slots.release()
                self.assertTrue(acquire(blocking=False))
                self.assertTrue(acquire(blocking=False))
                self.assertFalse(acquire(blocking=False))
                cohort._join_slots.release()
                cohort._join_slots.release()
                cohort.close()

    def test_join_permit_is_refunded_on_rpc_failure_and_cancel_after_acquire(self):
        for reason in ("rpc", "cancel-after-acquire"):
            with self.subTest(reason=reason):
                factory = Factory()
                cohort = PublicCohort(seed(), 12345, peer_factory=factory,
                    workers=4, playing_workers=32, match_join_slots=2,
                    monotonic=lambda: 0.0)
                signed = cohort._login(0)
                acquire = cohort._join_slots.acquire
                if reason == "rpc":
                    with patch.object(signed.peer, "match_join", side_effect=OSError("pure RPC failure")):
                        with self.assertRaises(OSError):
                            cohort._match_join(signed, 9.0)
                else:
                    def cancelled(*args, **kwargs):
                        accepted = acquire(*args, **kwargs)
                        cohort._stop.set()
                        return accepted
                    with patch.object(cohort._join_slots, "acquire", side_effect=cancelled), \
                         patch.object(signed.peer, "match_join", side_effect=AssertionError("IO after cancel")):
                        with self.assertRaisesRegex(CohortError, "cohort stopped"):
                            cohort._match_join(signed, 9.0)
                self.assertTrue(acquire(blocking=False))
                self.assertTrue(acquire(blocking=False))
                self.assertFalse(acquire(blocking=False))
                cohort._join_slots.release()
                cohort._join_slots.release()
                cohort.close()

    def test_original_fixture_deadline_is_absolute_and_checked_before_new_io(self):
        clock = [100.0]
        factory = Factory()
        cohort = PublicCohort(seed(), 12345, peer_factory=factory,
                              monotonic=lambda: clock[0], deadline_monotonic=101.0)
        cohort._check()
        clock[0] = 101.0
        with self.assertRaisesRegex(CohortError, "original fixture deadline"):
            cohort._login(0)
        self.assertFalse(factory.created)
        cohort.close()

    def test_invalid_absolute_deadlines_never_create_peers(self):
        factory = Factory()
        for deadline in (float("nan"), float("inf"), True, 99):
            with self.subTest(deadline=deadline), self.assertRaises(CohortError):
                PublicCohort(seed(), 12345, peer_factory=factory,
                             monotonic=lambda: 100, deadline_monotonic=deadline)
        self.assertFalse(factory.created)

    def test_expired_setup_cancels_and_joins_all_owners(self):
        clock = [100.0]
        factory = Factory()
        cohort = PublicCohort(seed(), 12345, peer_factory=factory, workers=4,
                             monotonic=lambda: clock[0], deadline_monotonic=101.0)
        clock[0] = 101.0
        with self.assertRaises(CohortError):
            cohort.start()
        self.assertTrue(cohort.closed)
        self.assertFalse(factory.created)
        self.assertFalse(cohort._maintenance.is_alive())

    def test_exact_2002_fixture_credentials_form_1001_disjoint_public_rooms(self):
        factory = Factory()
        cohort = PublicCohort(seed(), 12345, peer_factory=factory)
        try:
            rooms = cohort.start()
            self.assertEqual(len(rooms), 1001)
            self.assertEqual(len(cohort.players), 2002)
            self.assertEqual(len(factory.created), 2002)
            self.assertEqual({p for room in rooms for p in room.members}, set(range(1, 2003)))
            self.assertEqual(len({p.session for p in cohort.players.values()}), 2002)
            with self.assertRaises(CohortError):
                cohort.start()
        finally:
            cohort.close()
        self.assertFalse(cohort._maintenance.is_alive())
        self.assertTrue(all(peer.close_count == peer.socket.closes == 1 for peer in factory.created))
        cohort.close()

    def test_wrong_signed_identity_closes_every_early_registered_owner(self):
        factory = Factory(wrong_player=17)
        cohort = PublicCohort(seed(), 12345, peer_factory=factory)
        with self.assertRaisesRegex(CohortError, "setup failed"):
            cohort.start()
        self.assertTrue(cohort.closed)
        self.assertFalse(cohort._maintenance.is_alive())
        self.assertTrue(factory.created)
        self.assertTrue(all(p.closed and p.socket.closes == 1 for p in factory.created))

    def test_rejects_reduced_duplicate_and_unbounded_setup_inputs(self):
        value = seed()
        for accounts in (value.accounts[:-1], value.accounts[:-1] + (value.accounts[0],)):
            with self.assertRaises(CohortError):
                PublicCohort(SimpleNamespace(accounts=accounts, password=value.password), 12345)
        for workers in (0, 33, True):
            with self.assertRaises(CohortError):
                PublicCohort(value, 12345, workers=workers)

    def test_ready_keeps_original_nine_second_deadline(self):
        factory = Factory(never_ready=True)
        ticks = iter(range(100))
        cohort = PublicCohort(seed(), 12345, peer_factory=factory,
                              monotonic=lambda: next(ticks))
        peer = factory(12345, lambda p: cohort._register(0, p))
        signed = cohort._login(1)
        with factory.mutex:
            factory.joined.add(1)
            factory.joined.add(2)
        with self.assertRaisesRegex(CohortError, "Ready/Playing exceeded 9s"):
            cohort._playing(signed)
        cohort.close()

    def test_assigned_response_after_deadline_cannot_pass(self):
        factory = Factory()
        now = [0]
        cohort = PublicCohort(seed(), 12345, peer_factory=factory, monotonic=lambda: now[0])
        signed = cohort._login(0)
        factory.joined.add(2)
        original_join = signed.peer.match_join
        original_status = signed.peer.match_status

        def queued(key):
            ticket = original_join(key)
            ticket[4] = [1]
            return ticket

        def late_status(ticket):
            value = original_status(ticket)
            now[0] = 10
            return value

        signed.peer.match_join = queued
        signed.peer.match_status = late_status
        try:
            with self.assertRaisesRegex(CohortError, "assignment exceeded 9s"):
                cohort._playing(signed)
        finally:
            cohort.close()

    def test_read_only_setup_recovers_after_three_timeouts_within_existing_stage(self):
        clock = [0.0]
        cohort = PublicCohort(seed(), 12345, monotonic=lambda: clock[0])
        self.addCleanup(cohort.close)
        for operation in ("match_status", "room_status"):
            with self.subTest(operation=operation):
                attempts = 0

                def read():
                    nonlocal attempts
                    attempts += 1
                    clock[0] += 1.02
                    if attempts < 4:
                        raise PublicSetupTimeout("test server response selected timeout")
                    return "committed state"

                self.assertEqual(cohort._repeatable_setup(
                    cohort.now() + 9, operation, read), "committed state")
                self.assertEqual(attempts, 4)
                self.assertEqual(cohort.setup_retries[operation], 3)

    def test_ready_timeout_uses_committed_matching_membership_before_resubmitting(self):
        factory = Factory()
        cohort = PublicCohort(seed(), 12345, peer_factory=factory)
        self.addCleanup(cohort.close)
        signed = cohort._login(0)
        factory.joined.add(2)
        calls = []

        def timed_out_ready(state, player):
            calls.append(player)
            factory.ready.update((1, 2))
            raise PublicSetupTimeout("test server budget expired after durable Ready")

        signed.peer.ready = timed_out_ready
        room = cohort._playing(signed)
        self.assertEqual(room.members, (1, 2))
        self.assertEqual(calls, [1])
        self.assertEqual(cohort.reconciled_ready, 1)
        self.assertEqual(cohort.setup_retries["ready"], 0)

    def test_ready_rpc_time_is_part_of_original_deadline(self):
        factory = Factory()
        now = [0]
        cohort = PublicCohort(seed(), 12345, peer_factory=factory, monotonic=lambda: now[0])
        signed = cohort._login(0)
        factory.joined.add(2)

        def late_ready(*_):
            factory.ready.update((1, 2))
            now[0] = 10

        signed.peer.ready = late_ready
        try:
            with self.assertRaisesRegex(CohortError, "Ready/Playing exceeded 9s"):
                cohort._playing(signed)
        finally:
            cohort.close()

    def test_playing_response_after_deadline_cannot_pass(self):
        factory = Factory()
        now = [0]
        cohort = PublicCohort(seed(), 12345, peer_factory=factory, monotonic=lambda: now[0])
        signed = cohort._login(0)
        factory.joined.add(2)
        original_status = signed.peer.status
        calls = [0]

        def ready(*_):
            factory.ready.update((1, 2))

        def late_playing():
            calls[0] += 1
            value = original_status()
            if calls[0] == 2:
                now[0] = 10
            return value

        signed.peer.ready = ready
        signed.peer.status = late_playing
        try:
            with self.assertRaisesRegex(CohortError, "Ready/Playing exceeded 9s"):
                cohort._playing(signed)
        finally:
            cohort.close()

    def test_handoff_closes_only_parent_duplicate_after_observed_takeover(self):
        factory = Factory()
        cohort = PublicCohort(seed(), 12345, peer_factory=factory)
        peer = cohort._login(0).peer
        cohort.players = {1: SignedPlayer(1, 30001, 20001, b"hidden", peer)}
        cohort.ready = True
        descriptor = peer.socket.fileno()
        self.assertEqual(cohort.handoff_fd(1), descriptor)
        self.assertEqual(peer.socket.closes, 0)
        self.assertTrue(peer.handed_off)
        peer.ping_if_idle(777)  # A maintenance task selected before the fence.
        self.assertEqual(peer.pings, 0)
        with self.assertRaises(CohortError):
            cohort.handoff_fd(1)
        cohort.retire_hot_duplicate()
        self.assertEqual(peer.socket.closes, 1)
        with self.assertRaises(CohortError):
            cohort.retire_hot_duplicate()
        cohort.close()

    def test_real_peer_registers_before_fallible_socket_configuration(self):
        owners = []
        transport = FakeSocket(fail_config=True)
        with self.assertRaises(OSError):
            PublicPeer(12345, owners.append, connect=lambda *_: transport)
        self.assertEqual(len(owners), 1)
        owners[0].close()
        self.assertEqual(transport.closes, 1)

    def test_real_peer_handoff_fences_already_selected_ping_and_other_rpc(self):
        owners = []
        transport = FakeSocket()
        peer = PublicPeer(12345, owners.append, connect=lambda *_: transport)
        with peer.lock:
            peer.handed_off = True
        with patch.object(PublicPeer.__bases__[0], "rpc", side_effect=AssertionError("parent IO after fence")):
            peer.ping_if_idle(99)
            with self.assertRaises(CohortError):
                peer.rpc(12, b"", 13)
        peer.close()
        self.assertEqual(transport.closes, 1)

    def test_real_peer_checks_partial_wire_and_envelope_correlation(self):
        transport = FakeSocket()
        transport.incoming.extend(packet(envelope(13, 1, 13, unsigned_field(1, 99)), 2))
        peer = PublicPeer(12345, lambda _: None, connect=lambda *_: transport)
        try:
            self.assertEqual(scalar(parse(peer.rpc(12, unsigned_field(1, 99), 13)), 1), 99)
            self.assertEqual(len(transport.sent), 1)
            self.assertTrue(all(0 < value <= 1 for value in transport.timeouts))
        finally:
            peer.close()

    def test_real_peer_partial_reads_cannot_refresh_absolute_wait(self):
        transport = FakeSocket()
        transport.incoming.extend(packet(envelope(13, 1, 13, unsigned_field(1, 99)), 2))
        peer = PublicPeer(12345, lambda _: None, connect=lambda *_: transport)
        ticks = iter(i / 10 for i in range(100))
        try:
            with patch("PublicCohort.time.monotonic", side_effect=lambda: next(ticks)):
                with self.assertRaisesRegex(CohortError, "exceeded 1s"):
                    peer.rpc(12, unsigned_field(1, 99), 13)
            self.assertTrue(transport.incoming)
            waits = transport.timeouts[1:]
            self.assertEqual(waits, sorted(waits, reverse=True))
        finally:
            peer.close()

    def test_thread_start_failure_closes_without_joining_unstarted_thread(self):
        factory = Factory()
        cohort = PublicCohort(seed(), 12345, peer_factory=factory)
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("test start failure")):
            with self.assertRaisesRegex(CohortError, "setup failed"):
                cohort.start()
        self.assertTrue(cohort.closed)
        self.assertEqual(factory.created, [])
        cohort.close()

    def test_close_error_does_not_skip_other_registered_peers(self):
        factory = Factory()
        cohort = PublicCohort(seed(), 12345, peer_factory=factory)
        first = cohort._login(0).peer
        second = cohort._login(1).peer
        original = first.close
        with patch.object(first, "close", side_effect=OSError("test close failure")):
            with self.assertRaisesRegex(CohortError, "cleanup incomplete"):
                cohort.close()
        self.assertFalse(cohort.closed)
        self.assertTrue(second.closed)
        self.assertFalse(first.closed)
        cohort.close()
        self.assertTrue(first.closed)
        self.assertTrue(cohort.closed)

    def test_join_timeout_still_attempts_all_known_peer_closes(self):
        factory = Factory()
        cohort = PublicCohort(seed(), 12345, peer_factory=factory)
        peer = cohort._login(0).peer
        owner = SimpleNamespace(ident=123, join=lambda **_: None, is_alive=lambda: True)
        cohort._maintenance = owner
        with self.assertRaisesRegex(CohortError, "cleanup incomplete"):
            cohort.close()
        self.assertTrue(peer.closed)
        self.assertFalse(cohort.closed)
        owner.is_alive = lambda: False
        cohort.close()
        self.assertTrue(cohort.closed)

    def test_handoff_refuses_known_maintenance_failure(self):
        factory = Factory()
        cohort = PublicCohort(seed(), 12345, peer_factory=factory)
        signed = cohort._login(0)
        cohort.players, cohort.ready = {1: signed}, True
        cohort._failure = "test failure"
        with self.assertRaisesRegex(CohortError, "maintenance failed"):
            cohort.handoff_fd(1)
        self.assertFalse(signed.peer.handed_off)
        cohort.close()

    def test_real_peer_retains_socket_owner_when_close_raises(self):
        transport = FakeSocket()
        peer = PublicPeer(12345, lambda _: None, connect=lambda *_: transport)
        with patch.object(transport, "close", side_effect=OSError("test close failure")):
            with self.assertRaises(OSError):
                peer.close()
        self.assertIs(peer.socket, transport)
        self.assertTrue(peer.closed)
        peer.close()
        self.assertIsNone(peer.socket)
        self.assertEqual(transport.closes, 1)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Run the normal v0.9 journey against six real services and private stores."""

import argparse
import asyncio
import base64
from collections import Counter
import csv
from dataclasses import asdict
from pathlib import Path
import json
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), *(str(ROOT / "tests" / part)
                              for part in ("room", "auth", "gateway/net"))]
from JourneyProtocol import Bot, scalar
from OnlinePresenceIntegrationTest import parse, text
from PublicProcessFixture import DATABASE, FixtureConfig, PublicProcessFixture, ROLES, file_digest, require
from services.storage.database import Database
from services.storage.redis_store import RedisStore
from services.storage.seasons import SeasonTerms
from services.storage.settle_season import settle_season
from shared.runtime.protocol import Protocol

FULL_SECONDS = 7200
FULL_MATCHES = 1000
BATTLE_TICKS = 100
WALL_STEP_RECOVERY_SECONDS = 4
SEASON_ITEM = 1
SEASON_UNITS = 3
SLO = {"arena_rpc_server_duration_seconds": 0.1,
       "arena_rpc_client_duration_seconds": 0.2,
       "arena_tick_durable_ack_lag_seconds": 0.01}
ARTIFACTS = {"auth": "services/auth/ArenaAuth", "lobby": "services/lobby/ArenaLobby",
             "gateway": "services/gateway/app/ArenaServer", "room": "services/room/worker/ArenaRoom",
             "descriptor": "shared/generated/rpc.desc"}
METRIC = re.compile(r'(\w+)(?:\{([^}]*)\})?\s+([0-9.eE+-]+)$')
SANITIZER = re.compile(rb'ERROR: (?:Address|Leak|Thread)Sanitizer|WARNING: ThreadSanitizer|'
                       rb'FATAL: ThreadSanitizer|runtime error:|SUMMARY: .*Sanitizer')


def port_map():
    names = (*ROLES, *(r + "-health" for r in ROLES), "gateway-ws", "lobby-input-mux")
    reservations = []
    try:
        for name in names:
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            reservations.append(listener)
            listener.bind(("127.0.0.1", 0))
        return {name: listener.getsockname()[1] for name, listener in zip(names, reservations)}
    finally:
        for listener in reservations:
            listener.close()


class AuditReceiver:
    def __init__(self):
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.count = 0
        self.failure = None
        self.worker = None

    def __enter__(self):
        return self

    def bind(self, path):
        self.socket.bind(str(path))
        self.socket.settimeout(.1)
        self.worker = threading.Thread(target=self.receive, name="v09-audit")
        self.worker.start()

    def receive(self):
        try:
            while not self.stop.is_set():
                try:
                    record = json.loads(self.socket.recv(8192))
                except socket.timeout:
                    continue
                if record.get("event") == "chat_audit":
                    with self.lock:
                        self.count += 1
        except (OSError, ValueError) as error:
            with self.lock:
                self.failure = type(error).__name__

    def chat_count(self):
        with self.lock:
            require(self.failure is None, "private audit receiver failed")
            return self.count

    def __exit__(self, *_):
        self.stop.set()
        if self.worker is not None:
            self.worker.join()
        self.socket.close()


class Fixture(PublicProcessFixture):
    max_run_limit_seconds = FULL_SECONDS + 180

    def _write_runtime(self):
        super()._write_runtime()
        self.audit.bind(self.config.root / "socket" / "audit.sock")

    def _launcher_environment(self):
        return super()._launcher_environment() | {
            "ARENA_METRICS": "1",
            "ARENA_STRUCTURED_LOG_SOCKET": str(self.config.root / "socket" / "audit.sock"),
            "ARENA_STRUCTURED_LOG_PLAYER_KEY": self.audit_key,
        }


def proc_resources(pid):
    status = Path("/proc") / str(pid) / "status"
    labels = {"VmRSS": "rss_kib", "RssAnon": "rss_anon_kib",
              "RssFile": "rss_file_kib", "RssShmem": "rss_shmem_kib"}
    memory = {}
    for line in status.read_text().splitlines():
        name, _, value = line.partition(":")
        if name in labels:
            memory[labels[name]] = int(value.split()[0])
    require("rss_kib" in memory, "process RSS unavailable")
    return {"fd": sum(1 for entry in status.parent.joinpath("fd").iterdir()), **memory}


def read_slo(port):
    values = Counter()
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=2) as response:
        body = response.read(16_385)
    require(len(body) <= 16_384, "metric reply exceeds service bound")
    for line in body.decode("ascii").splitlines():
        match = METRIC.fullmatch(line)
        if not match:
            continue
        name, labels, value = match.groups()
        if name.endswith("_count") and name[:-6] in SLO:
            values[name] += int(float(value))
        if name.endswith("_bucket") and name[:-7] in SLO:
            bound = re.search(r'(?:^|,)le="([^"]+)"', labels or "")
            if bound:
                values[f"{name}:{bound[1]}"] += int(float(value))
                if float(bound[1]) == SLO[name[:-7]]:
                    values[name] += int(float(value))
    return dict(values)


def evaluate_slo(samples):
    output = {}
    for role in ROLES:
        families = {}
        for family, threshold in SLO.items():
            count, bucket = family + "_count", family + "_bucket"
            records = [(row["seconds"], row["metrics"][role].get(count, 0),
                        row["metrics"][role].get(bucket, 0)) for row in samples]
            total, timely = records[-1][1] - records[0][1], records[-1][2] - records[0][2]
            if total == 0:
                continue
            require(0 <= timely <= total, "invalid cumulative SLO counters")
            start, failing_since, longest = 0, None, 0
            for now, seen, on_time in records:
                while start + 1 < len(records) and records[start + 1][0] <= now - 30:
                    start += 1
                then, old_seen, old_on_time = records[start]
                require(seen >= old_seen and on_time >= old_on_time, "SLO counter regressed")
                window = seen - old_seen
                bad = now - then >= 30 and window >= 20 and (on_time - old_on_time) * 100 < window * 99
                if bad:
                    failing_since = now if failing_since is None else failing_since
                    longest = max(longest, now - failing_since)
                else:
                    failing_since = None
            first = samples[0]["metrics"][role]
            last = samples[-1]["metrics"][role]
            bounds = sorted((float(k.split(":", 1)[1]), value - first.get(k, 0))
                            for k, value in last.items() if k.startswith(bucket + ":"))
            require(bool(bounds) and bounds[-1][1] == total, "incomplete SLO histogram")
            p99 = next(limit for limit, observations in bounds if observations * 100 >= total * 99)
            families[family] = {"threshold_ms": threshold * 1000, "count": total, "within": timely,
                                "p99_upper_ms": None if p99 == float("inf") else p99 * 1000,
                                "longest_bad_window_s": longest,
                                "passed": timely * 100 >= total * 99 and longest < 15}
        output[role] = families
    return output


def resource_slopes(samples):
    if len(samples) < 3:
        return {}
    times = [s["seconds"] / 3600 for s in samples]
    center = sum(times) / len(times)
    spread = sum((t - center) ** 2 for t in times)
    groups = {}
    for role in samples[0]["resources"]:
        groups[role] = {}
        for key in ("fd", "rss_kib"):
            values = [row["resources"][role][key] for row in samples]
            mean = sum(values) / len(values)
            slope = sum((t - center) * (v - mean) for t, v in zip(times, values)) / spread
            groups[role][key] = 100 * slope / mean if mean else 0
    return groups



class ReplyRejected(Exception):
    """Keep a business error attributable without retaining the wire payload."""

    def __init__(self, request_id, request_msg, expected_msg, error_code):
        super().__init__(f"request {request_id} message {request_msg} rejected with code {error_code}")
        self.details = {"request_id": request_id, "request_msg": request_msg,
                        "expected_msg": expected_msg, "error_code": error_code}


def rejected_reply(error, request_id, request_msg, expected_msg):
    fields = error.args[0] if len(error.args) == 1 else None
    if not isinstance(fields, dict) or scalar(fields, 1) != request_id or scalar(fields, 4) != 14:
        return None
    payload = scalar(fields, 14, b"")
    if not isinstance(payload, bytes):
        return None
    error_code = scalar(parse(payload), 1)
    return ReplyRejected(request_id, request_msg, expected_msg, error_code)


def token_active_at(token):
    """Read the signature-independent absolute boundary for the test's own token."""
    _, claims, _ = token.split(b".")
    payload = json.loads(base64.urlsafe_b64decode(claims + b"=" * (-len(claims) % 4)))
    issued, active = payload["iat"], payload["nbf"]
    require(type(issued) is int and issued == active, "invalid local fixture token time")
    return active


class Journey:
    def __init__(self, fixture, protocol, epoch, redis_pid, samples_path):
        self.fixture = fixture
        self.protocol = protocol
        self.start = epoch
        self.redis_pid = redis_pid
        self.next_sample = epoch
        self.samples = []
        self.samples_path = samples_path
        self.operations = 0
        self.errors = 0
        self.wall_step_retries = 0
        self.last_reconnect_rejection = None
        self.last_rejected_reply = None

    def sample(self, force=False):
        now = time.monotonic()
        if not force and now < self.next_sample:
            return
        self.next_sample = now + 5
        live = self.fixture.snapshot()
        owners = {role: record["pid"] for role, record in live["roles"].items()}
        owners.update(postgres=live["postgres"]["pid"], redis=self.redis_pid)
        ports = self.fixture.config.ports
        row = {"seconds": now - self.start, "resources": {role: proc_resources(pid)
                                                         for role, pid in owners.items()},
               "metrics": {role: read_slo(ports[role + "-health"]) for role in ROLES}}
        self.samples.append(row)
        with self.samples_path.open("a") as stream:
            stream.write(json.dumps(row, separators=(",", ":")) + "\n")

    def wait(self, predicate, deadline, label):
        while time.monotonic() < deadline:
            self.sample()
            value = predicate()
            if value:
                return value
            time.sleep(.14)
        raise RuntimeError("timed out waiting for " + label)

    def bot(self, ws):
        port = self.fixture.config.ports["gateway-ws" if ws else "gateway"]
        bot = Bot((port, ws))
        original = bot.rpc

        def counted(msg, payload, response_msg=None, error=None):
            self.operations += 1
            try:
                return original(msg, payload, response_msg, error)
            except OSError:
                self.errors += 1
                raise
            except AssertionError as exc:
                self.errors += 1
                rejected = rejected_reply(exc, bot.request_id, msg, response_msg)
                if rejected is not None:
                    self.last_rejected_reply = dict(rejected.details, websocket=ws)
                    raise rejected from None
                raise
        bot.rpc = counted
        return bot

    def login(self, bot, index):
        account = self.fixture.seed.accounts[index]
        payload = text(1, account.account_name.encode()) + text(2, self.fixture.seed.password.encode())
        fields = parse(bot.rpc(10, payload, 11))
        require(scalar(fields, 1) == 1 and scalar(fields, 4) == account.player_id, "incorrect login identity")
        return account.player_id, scalar(fields, 2), scalar(fields, 6)

    def reconnect(self, token):
        peer = self.bot(True)
        try:
            attempt_wall = time.time()
            deadline = time.monotonic() + WALL_STEP_RECOVERY_SECONDS
            try:
                return peer, peer.login(token=token)
            except ReplyRejected as rejected:
                if rejected.details["error_code"] != 1003:
                    raise
                active_at = token_active_at(token)
                observed_wall = time.time()
                self.last_reconnect_rejection = dict(request_started_wall=attempt_wall,
                                                     rejection_seen_wall=observed_wall,
                                                     token_active_from_wall=active_at)
                # A realtime step can occur while Auth is handling the request.
                if not 0 < active_at - min(attempt_wall, observed_wall) <= WALL_STEP_RECOVERY_SECONDS:
                    raise
                # Real UTC stepped backwards. Wait for the same token's strict
                # not-before boundary; the rejected request stays in the error rate.
                self.wait(lambda: time.time() >= active_at, deadline, "token UTC validity")
                self.wall_step_retries += 1
                peer.close()
                peer = self.bot(True)
                return peer, peer.login(token=token)
        except BaseException:
            peer.close()
            raise

    def message(self, name):
        return self.protocol.message("arena.protocol." + name)

    def aoi(self, peer, ack=None):
        request = self.message("RoomSnapshotRequest")()
        request.aoi.radius = 1
        if ack is not None:
            request.aoi.ack.CopyFrom(ack)
        response = self.message("RoomSnapshotResponse").FromString(peer.rpc(52, request.SerializeToString(), 53))
        require(response.HasField("aoi") and not response.HasField("state"), "missing scoped AOI response")
        return response.aoi

    def run_match(self, index):
        begin = time.monotonic()
        alice, bob = self.bot(False), None
        try:
            bob = self.bot(True)
            first, token, session = self.login(alice, 2 * index)
            second, _, _ = self.login(bob, 2 * index + 1)
            a_ticket = scalar(alice.match_join(1), 2)
            b_ticket = scalar(bob.match_join(1), 2)
            require(a_ticket and b_ticket, "missing ticket")

            def assigned():
                record = alice.match_status(a_ticket)
                return record if scalar(record, 4) == 3 and scalar(record, 13) else None

            assigned = self.wait(assigned, begin + 6, "paired room")
            match, room = scalar(assigned, 9), scalar(assigned, 13)
            other = bob.match_status(b_ticket)
            require((scalar(other, 9), scalar(other, 13)) == (match, room), "participants disagree on allocation")
            state = alice.status()
            alice.ready(state, first)
            bob.ready(state, second)

            def playing():
                state = alice.status()
                return state if state["phase"] == 3 else None

            state = self.wait(playing, begin + 8, "Playing")
            frame = state["snapshot"]
            visible = self.aoi(alice)
            require(visible.HasField("full") and [e.player_id for e in visible.full.entities] == [second],
                    "initial AOI did not contain exactly the opponent")
            frame, outcome = bob.control(frame, second, 1, 1, 0)
            require(outcome == 1, "valid control was rejected")
            moved = self.aoi(alice, visible.target)
            require(moved.HasField("delta") and
                    [(e.kind, e.entity.player_id, e.entity.x) for e in moved.delta.changes] == [(2, second, 1)],
                    "AOI did not expose the committed move")
            frame, outcome = bob.control(frame, second, 2, 1, 0)
            require(outcome == 1, "second legal move was rejected")
            departed = self.aoi(alice, moved.target)
            require(departed.HasField("delta") and
                    [(e.kind, e.entity.player_id) for e in departed.delta.changes] == [(3, second)],
                    "AOI did not remove the departing opponent")

            body = b"normal-match-chat"
            send = self.message("ChatSendRequest")(room=True, body=body)
            receipt = self.message("ChatSendResponse").FromString(alice.rpc(60, send.SerializeToString(), 61))
            inbox = self.message("ChatPollResponse").FromString(bob.rpc(62, b"", 63))
            require(receipt.outcome == 1, f"chat rejected with outcome {receipt.outcome}")
            require([(m.event_id, m.sender, m.room, m.body) for m in inbox.messages]
                    == [(receipt.event_id, first, room, body)], "chat was not delivered exactly once")

            alice.close()
            alice, grant = self.reconnect(token)
            require(grant["resumed"] and grant["session"] == session and grant["room"] == room,
                    "reconnect changed session or room")
            resumed = self.aoi(alice, departed.target)
            require(resumed.HasField("full") and not resumed.full.entities and
                    resumed.target.snapshot.session_epoch > departed.target.snapshot.session_epoch,
                    "reconnect reused an obsolete AOI baseline")
            _, outcome = alice.control(frame, first, 1, -1, 0)
            require(outcome == 1, "resumed participant could not apply input")

            def finished():
                final = bob.status()
                return final if final["phase"] == 5 else None

            final = self.wait(finished, begin + 15, "durable settlement")
            result = alice.result(match)
            require(result == bob.result(match) == final["settlement"] and result["reason"] == 1
                    and result["checksum"] == final["snapshot"]["checksum"]
                    and final["played"] == final["duration"] == BATTLE_TICKS,
                    "settlement differs from the completed game")
            require(alice.query()["room"] == bob.query()["room"] == 0, "settled roster remains bound")
            return {"match": match, "room": room, "player_a": first, "player_b": second,
                    "tick": result["tick"], "checksum": result["checksum"], "winner": result["winner"],
                    "elapsed_ms": round((time.monotonic() - begin) * 1000, 3)}
        finally:
            alice.close()
            if bob is not None:
                bob.close()


def inventory(connection):
    return Counter({(int(p), int(i)): int(q) for p, i, q in connection.execute(
        "SELECT player_id,item_id,quantity FROM arena.inventory")})


def reconcile_matches(connection, ledger):
    rows = connection.execute("""
        SELECT m.match_id,m.final_tick,m.final_checksum,m.winner_player_id,
               m.state,s.state,s.result_payload,o.payload
        FROM arena.game_match m
        LEFT JOIN arena.settlement s ON s.match_id=m.match_id
        LEFT JOIN arena.outbox o USING(settlement_id)
    """).fetchall()
    expected = {row["match"]: row for row in ledger}
    require(len(rows) == len(expected) == len(ledger), "missing or repeated durable match")
    approved = Counter()
    scores = Counter()
    for match, tick, checksum, winner, state, settled, payload, emitted in rows:
        row = expected[int(match)]
        require((int(tick), int(checksum), int(winner or 0), state, settled)
                == (row["tick"], row["checksum"], row["winner"], "completed", "committed"),
                "stored match differs from its public receipt")
        require(payload == emitted and str(payload["match_id"]) == str(row["match"]),
                "settlement and canonical outbox differ")
        for player in (row["player_a"], row["player_b"]):
            scores[player] += 1 + (player == row["winner"])
        for reward in payload["rewards"]:
            pair = (int(reward["player_id"]), int(reward["item_id"]))
            require(pair[0] in (row["player_a"], row["player_b"]), "reward outside cohort")
            approved[pair] += int(reward["quantity"])
    actual = Counter({(int(p), int(i)): int(q) for p, i, q in connection.execute(
        "SELECT player_id,item_id,sum(quantity) FROM arena.asset_ledger GROUP BY player_id,item_id")})
    require(approved == actual, "settlement reward ledger mismatch")
    return scores, approved


async def season_close(redis_path, database, scores):
    board = "v09:soak"
    limit = min(len(scores), 10)
    terms = SeasonTerms(board, 1, SEASON_ITEM, SEASON_UNITS, limit)
    redis = RedisStore(unix_socket_path=redis_path, max_batch=256)
    try:
        rows = list(scores.items())
        for i in range(0, len(rows), 256):
            await redis.put_season_scores(board, rows[i:i + 256])
        settled = await settle_season(database, redis, terms)
        replay = await settle_season(database, redis, terms)
        require(replay == settled and settled.complete and settled.total == len(rows)
                and settled.rewarded == limit, "season did not settle idempotently")
        return asdict(settled)
    finally:
        await redis.close()


def seed_item(connection):
    connection.execute("INSERT INTO arena.item(item_id,item_code,display_name) "
                       "VALUES (%s,'v09-season','Season award') ON CONFLICT (item_id) DO NOTHING",
                       (SEASON_ITEM,))


def run_season(fixture, connection, redis_path, ledger, baseline):
    scores, expected = reconcile_matches(connection, ledger)
    require(inventory(connection) == baseline + expected, "inventory diverged before season close")
    config = fixture.config
    params = {"host": str(config.root / "socket"), "port": 5432, "dbname": DATABASE,
              "user": "arena_test", "connect_timeout": 2, "application_name": "arena-v09-soak"}
    with Database(kwargs=params, max_size=1, max_waiting=1) as database:
        summary = asyncio.run(season_close(redis_path, database, scores))
        require(database.stats["checked_out"] == 0, "season operation held a pool loan")
    standings = [(int(p), int(s)) for p, s in connection.execute(
        "SELECT player_id,score FROM arena.season_standing WHERE board='v09:soak' ORDER BY ordinal")]
    require(standings == sorted(scores.items(), key=lambda p: (p[1], p[0]), reverse=True),
            "season ranking does not match settled matches")
    rewarded = {int(p) for (p,) in connection.execute(
        "SELECT player_id FROM arena.season_reward WHERE board='v09:soak'")}
    require(rewarded == {p for p, _ in standings[:10]}, "wrong seasonal reward recipients")
    for player in rewarded:
        expected[player, SEASON_ITEM] += SEASON_UNITS
    require(inventory(connection) == baseline + expected, "final asset conservation mismatch")
    summary.update(asset_difference=0, match_outboxes=len(ledger), leaderboard_source="settled_matches")
    return summary


def idle(journey, deadline):
    while (remaining := deadline - time.monotonic()) > 0:
        journey.sample()
        time.sleep(min(remaining, 1))


def sanitizer_findings(logs):
    findings = 0
    for path in logs.glob("*.log"):
        with path.open("rb") as stream:
            findings += sum(bool(SANITIZER.search(line)) for line in stream)
    return findings


def fixture_config(args, output):
    sources = ("tests/lobby/V09Soak.py", "tests/lobby/PublicProcessFixture.py", "tools/runtime/RunServices.py", "deploy/prometheus/arena.rules.yml",
               "services/storage/settle_season.py", "shared/proto/envelope.proto")
    commit = subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=ROOT, text=True).strip()
    return FixtureConfig(
        ROOT, args.build_dir, Path(sys.executable), args.pg_bin, output / "run", commit,
        {name: file_digest(ROOT / name) for name in sources},
        {role: file_digest(args.build_dir / name) for role, name in ARTIFACTS.items()}, port_map(),
        capacity_environment={"ARENA_TRANSPORT_LEASE_MS": "12000", "ARENA_BATTLE_TICKS": str(BATTLE_TICKS),
                              "ARENA_ROOM_RPC_IDLE_CONNECTIONS": "32",
                              "ARENA_ROOM_RPC_CONNECTION_REUSE": "1",
                              "ARENA_LOBBY_RPC_CONNECTION_REUSE": "1"},
        pg_share=args.pg_share, pg_lib=args.pg_lib, startup_timeout=25,
        max_run_seconds=args.seconds + Fixture.max_run_limit_seconds - FULL_SECONDS, input_mux_enabled=True, public_measurement_logs=True,
    )


def exercise(args, output, report):
    config = fixture_config(args, output)
    report["commit"] = config.source_commit
    protocol = Protocol(config.build / ARTIFACTS["descriptor"])
    fixture = Fixture(config)
    fixture.audit_key = secrets.token_hex(32)
    ledger = []
    with AuditReceiver() as audit:
        fixture.audit = audit
        run_fixture(args, output, report, protocol, fixture, audit, ledger)
    require(fixture.closed and not fixture.attestation_failed and len(fixture.roles) == 6,
            "service lifecycle validation failed")
    findings = sanitizer_findings(fixture.logs)
    report.update(graceful_services=len(fixture.roles), sanitizer_diagnostics=findings)
    require(findings == 0, "sanitizer reported a failure")
    return report


def run_fixture(args, output, report, protocol, fixture, audit, ledger):
    config = fixture.config
    with fixture:
        redis_path = config.root / "socket" / "redis.sock"
        with (output / "redis.log").open("xb") as log:
            redis = subprocess.Popen([str(args.redis_bin), "--port", "0", "--unixsocket",
                                      str(redis_path), "--unixsocketperm", "700", "--dir", str(output),
                                      "--save", "", "--appendonly", "no", "--maxmemory", "32mb",
                                      "--maxmemory-policy", "noeviction", "--loglevel", "warning"],
                                     stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                     cwd=output, start_new_session=True)
            try:
                fixture._until(lambda: redis.poll() is None and redis_path.is_socket(), 5, "private Redis")
                with fixture._connection() as connection, (output / "matches.csv").open("x", newline="") as stream:
                    seed_item(connection)
                    baseline = inventory(connection)
                    start = time.monotonic()
                    journey = Journey(fixture, protocol, start, redis.pid, output / "samples.jsonl")
                    report["samples"] = journey.samples
                    journey.sample(force=True)
                    writer = csv.DictWriter(stream, fieldnames=("match", "room", "player_a", "player_b",
                                                               "tick", "checksum", "winner", "elapsed_ms"))
                    writer.writeheader()
                    period = (args.seconds - 8) / args.matches
                    try:
                        for index in range(args.matches):
                            idle(journey, start + index * period)
                            state = journey.run_match(index)
                            ledger.append(state)
                            writer.writerow(state)
                            stream.flush()
                            report["completed_matches"] = len(ledger)
                            if len(ledger) % 25 == 0:
                                print(json.dumps({"completed": len(ledger), "seconds": time.monotonic() - start}),
                                      flush=True)
                    finally:
                        report.update(elapsed_seconds=time.monotonic() - start,
                                      operations=journey.operations, business_errors=journey.errors,
                                      wall_step_retries=journey.wall_step_retries,
                                      last_reconnect_rejection=journey.last_reconnect_rejection,
                                      last_rejected_reply=journey.last_rejected_reply)
                    report["season"] = run_season(fixture, connection, redis_path, ledger, baseline)
                    idle(journey, start + args.seconds)
                    journey.sample(force=True)
                    report.update(elapsed_seconds=time.monotonic() - start, audit_events=audit.chat_count(),
                                  slo=evaluate_slo(journey.samples),
                                  steady_percent_per_hour=resource_slopes(
                                      [row for row in journey.samples if row["seconds"] >= 900]))
                    require(report["audit_events"] == args.matches, "missing or repeated chat audit")
            finally:
                failed = sys.exc_info()[0] is not None
                if redis.poll() is None:
                    redis.terminate()
                report["redis_exit_code"] = redis.wait(timeout=10)
                if not failed:
                    require(report["redis_exit_code"] == 0, "private Redis did not close gracefully")



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("build-dir", "pg-bin", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--pg-share", type=Path)
    parser.add_argument("--pg-lib", type=Path)
    parser.add_argument("--redis-bin", type=Path, default=Path("/usr/bin/redis-server"))
    parser.add_argument("--seconds", type=int, default=FULL_SECONDS)
    parser.add_argument("--matches", type=int, default=FULL_MATCHES)
    args = parser.parse_args()
    if not 14 <= args.seconds <= FULL_SECONDS or not 1 <= args.matches <= 1001:
        parser.error("outside bounded duration or private seed size")
    if args.seconds - 8 < args.matches * 6:
        parser.error("schedule must leave six seconds per complete match and eight for season close")
    for key in ("build_dir", "pg_bin", "pg_share", "pg_lib"):
        if getattr(args, key) is not None:
            setattr(args, key, getattr(args, key).resolve(strict=True))
    # Redis dispatches by invocation name, including on symlinked installs.
    args.redis_bin = args.redis_bin.absolute()
    if not args.redis_bin.is_file():
        parser.error("Redis server executable is missing")
    args.output.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="v09-", dir=args.output.resolve()))
    report = {"profile": "normal-soak", "requested_seconds": args.seconds, "requested_matches": args.matches,
              "completed_matches": 0, "passed": False}
    print(json.dumps({"report": str(output / "report.json")}), flush=True)
    try:
        exercise(args, output, report)
        report["functional_smoke_passed"] = True
        full = (args.seconds == FULL_SECONDS and args.matches >= FULL_MATCHES)
        entries = [(family, value) for group in report["slo"].values() for family, value in group.items()]
        slopes = [value for row in report["steady_percent_per_hour"].values() for value in row.values()]
        report["soak_gates_passed"] = (full and report["elapsed_seconds"] >= FULL_SECONDS and report["completed_matches"] >= FULL_MATCHES
            and report["business_errors"] * 1000 < report["operations"]
            and set(SLO) == {family for family, _ in entries} and all(value["passed"] for _, value in entries)
            and bool(slopes) and all(value < 1 for value in slopes))
        report["passed"] = report["soak_gates_passed"] if full else True
    except (Exception, KeyboardInterrupt) as error:
        report["error"] = type(error).__name__
        traceback = error.__traceback__
        while traceback.tb_next is not None:
            traceback = traceback.tb_next
        report["error_line"] = f"{Path(traceback.tb_frame.f_code.co_filename).name}:{traceback.tb_lineno}"
        if type(error) is RuntimeError and str(error).startswith("timed out waiting for "):
            report["error_detail"] = str(error)
        elif type(error).__name__ == "FixtureError":
            report["error_detail"] = str(error)
    finally:
        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key not in ("samples", "slo")}), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

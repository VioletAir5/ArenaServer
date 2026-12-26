#!/usr/bin/env python3
"""Run two real public TCP bots against explicitly prepared loopback services.

The private accounts JSON contains exactly two {account,password} entries under
"accounts" and must be owner-readable only. No service or database is started.
A fixed-seed plan is reproducible; actual outcomes are independently recorded.
"""
from array import array
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from BusinessProtocol import Peer, ProtocolError, blob, fields, managed, number, scalar, settlement, sint, snapshot

SECOND = 1_000_000_000
MAX_RECORDS = 10000
HDR_MAX_LATENCY_NS = 300 * SECOND
HDR_SIGNIFICANT_DIGITS = 3
SCENARIOS = ("login", "match", "battle", "reconnect")
PHASES = (
    "login", "resume", "match_join", "match_status", "room_status",
    "ready", "inputs", "settlement", "session_state",
)
SAMPLE_FIELDS = frozenset((
    "phase", "bot", "connection_generation", "message", "event", "window",
    "sequence", "input_status", "intended_due_ns", "scheduler_seen_ns",
    "request_started_ns", "request_id", "send_started_ns", "write_completed_ns",
    "reply_received_ns", "terminal_ns", "outcome", "code", "outcome_uncertain",
    "validation_completed_ns"))
OUTCOMES = frozenset(("ok", "business_error", "input_rejected", "transport_timeout",
    "transport_error", "invalid_reply", "invalid_business_reply", "not_sent_deadline",
    "not_sent_scheduler_late", "not_sent_busy", "not_sent_closed"))
MASK = 2**64 - 1


class LoadError(RuntimeError):
    """Fixed classifications only: never include protocol or credential bytes."""


def require(condition, reason):
    if not condition:
        raise LoadError(reason)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class Spec:
    seed: int = 1
    input_events: int = 20
    rate: int = 20
    max_run_seconds: int = 60

    def __post_init__(self):
        require(type(self.seed) is int and 0 <= self.seed <= MASK, "seed_bound")
        require(type(self.input_events) is int and 4 <= self.input_events <= 2000
                and self.input_events % 4 == 0, "input_count_bound")
        require(type(self.rate) is int and 1 <= self.rate <= 200, "rate_bound")
        require(type(self.max_run_seconds) is int and 10 <= self.max_run_seconds <= 120,
                "run_bound")
        require(self.input_events / self.rate + 5 < self.max_run_seconds, "run_budget")


class Choices:
    """Versioned SplitMix64 choices; independent of Python random versions."""
    def __init__(self, seed):
        self.state = seed

    def next(self):
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK
        value = self.state
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & MASK
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & MASK
        return value ^ (value >> 31)


def plan(spec):
    rng = Choices(spec.seed)
    first, reconnect = rng.next() & 1, rng.next() & 1
    joins = [rng.next() or 1, rng.next() or 1]
    if joins[0] == joins[1]:
        joins[1] = (joins[1] % MASK) + 1
    sequences, actions = [0, 0], []
    half = spec.input_events // 2
    for index in range(spec.input_events):
        bot = (index + first) & 1
        sequences[bot] += 1
        actions.append(dict(event=index, bot=bot, sequence=sequences[bot],
            dx=rng.next() % 3 - 1, dy=rng.next() % 3 - 1,
            window=index // half, offset_ns=((index % half) * SECOND) // spec.rate))
    value = dict(version=1, algorithm="splitmix64-v1", spec=asdict(spec),
                 login_order=[first, 1 - first], reconnect_bot=reconnect,
                 join_keys=joins, inputs=actions,
                 timing="two fixed open-loop input windows separated by an orderly reconnect barrier")
    return value, hashlib.sha256(canonical(value).encode()).hexdigest()


def wait_until(due, deadline, now_ns, sleep):
    require(due < deadline, "whole_deadline")
    while now_ns() < due:
        require(now_ns() < deadline, "whole_deadline")
        sleep(min((due - now_ns()) / SECOND, 0.01))
    require(now_ns() < deadline, "whole_deadline")


def percentiles(values):
    if not values:
        return dict(count=0, p50=None, p95=None, p99=None, maximum=None)
    ordered = sorted(values)
    result = {"count": len(ordered), "maximum": ordered[-1]}
    for name, percent in (("p50", 50), ("p95", 95), ("p99", 99)):
        result[name] = ordered[max(0, (len(ordered) * percent + 99) // 100 - 1)]
    return result


class Recorder:
    """Serialize bounded samples; no response payload or account is accepted."""
    def __init__(self, stream=None):
        self.stream, self.lock = stream, threading.Lock()
        self.count, self.outcomes = 0, Counter()
        self.first_login_frame_write_ns = None
        self.rpc_elapsed, self.reply_elapsed, self.due_elapsed = array("Q"), array("Q"), array("Q")
        self.phases = {key: array("Q") for key in PHASES}

    def observe(self, row):
        with self.lock:
            require(set(row) <= SAMPLE_FIELDS and row["outcome"] in OUTCOMES
                    and row["phase"] in self.phases and all(
                        value is None or isinstance(value, (int, bool))
                        for key, value in row.items() if key not in ("phase", "outcome")),
                    "sample_schema")
            require(self.count < MAX_RECORDS, "sample_bound")
            self.count += 1
            require(row["phase"] in self.phases, "sample_schema")
            self.outcomes[row["outcome"]] += 1
            if row["phase"] == "login" and self.first_login_frame_write_ns is None:
                self.first_login_frame_write_ns = row.get("write_completed_ns")
            if row.get("send_started_ns") is not None:
                elapsed = row["terminal_ns"] - row["send_started_ns"]
                self.rpc_elapsed.append(elapsed)
                self.phases[row["phase"]].append(elapsed)
                if row.get("reply_received_ns") is not None:
                    self.reply_elapsed.append(row["reply_received_ns"] - row["send_started_ns"])
                    self.due_elapsed.append(row["reply_received_ns"] - row["intended_due_ns"])
            if self.stream:
                self.stream.write(canonical(row) + "\n")

    def summary(self):
        with self.lock:
            return dict(rows=self.count, outcomes=dict(self.outcomes),
                        first_login_frame_write_ns=self.first_login_frame_write_ns,
                        all_sent_terminal_ns=percentiles(self.rpc_elapsed),
                        all_received_reply_ns=percentiles(self.reply_elapsed),
                        intended_due_to_reply_ns=percentiles(self.due_elapsed),
                        terminal_latency_by_phase_ns={key: percentiles(value)
                            for key, value in self.phases.items()},
                        maximum_rows=MAX_RECORDS)


def sample_window(actions, origin, rate, deadline, submit, available, observe,
                  now_ns=time.monotonic_ns, sleep=time.sleep):
    """Freeze due times once; occupied peers produce a sample, never backlog."""
    pending, outcomes = {}, {}
    end = origin + (len(actions) * SECOND) // rate

    def collect(bot):
        event, future = pending.pop(bot)
        outcomes[event] = future.result()

    try:
        for action in actions:
            due = origin + action["offset_ns"]
            if due < deadline and now_ns() < deadline:
                try:
                    wait_until(due, deadline, now_ns, sleep)
                except LoadError:
                    require(now_ns() >= deadline, "scheduler_clock")
            seen = now_ns()
            bot = action["bot"]
            if bot in pending and pending[bot][1].done():
                collect(bot)
            expired = due >= deadline or seen >= deadline
            late = seen - due >= max(1, SECOND // rate)
            if expired or late or bot in pending or not available(bot):
                reason = ("not_sent_deadline" if expired else
                          "not_sent_scheduler_late" if late else
                          "not_sent_busy" if bot in pending else "not_sent_closed")
                outcome = dict(event=action["event"], bot=bot, outcome=reason,
                               code=0, input_status=None, sequence=action["sequence"])
                row = dict(phase="inputs", window=action["window"], **outcome,
                           intended_due_ns=due, scheduler_seen_ns=seen,
                           request_started_ns=None, send_started_ns=None,
                           write_completed_ns=None, reply_received_ns=None,
                           terminal_ns=seen, request_id=None)
                observe(row)
                outcomes[action["event"]] = outcome
            else:
                pending[bot] = action["event"], submit(action, due, seen)
        if end < deadline and now_ns() < end:
            try:
                wait_until(end, deadline, now_ns, sleep)
            except LoadError:
                require(now_ns() >= deadline, "scheduler_clock")
    finally:
        for bot in tuple(pending):
            collect(bot)
    normalized = [{key: outcomes[action["event"]][key] for key in (
        "event", "bot", "outcome", "code", "input_status", "sequence")}
        for action in actions]
    sends = [row.get("send_started_ns") for row in outcomes.values()
             if row.get("send_started_ns") is not None]
    writes = [row.get("write_completed_ns") for row in outcomes.values()
              if row.get("write_completed_ns") is not None]
    arrivals = sum(origin <= value < end for value in writes)
    rate_error = abs(arrivals - len(actions)) / len(actions)
    maximum_lag = max((row["send_started_ns"] - row["intended_due_ns"]
        for row in outcomes.values() if row.get("send_started_ns") is not None), default=0)
    return dict(origin_ns=origin, end_ns=end, planned=len(actions), send_attempts=len(sends),
                complete_frame_writes=len(writes),
                not_sent=len(actions) - len(sends), frame_writes_in_window=arrivals,
                client_frame_writes_per_second=arrivals * SECOND / (end - origin),
                arrival_rate_error_fraction=rate_error, maximum_dispatch_lag_ns=maximum_lag,
                normalized_outcomes=normalized,
                normalized_outcomes_sha256=hashlib.sha256(canonical(normalized).encode()).hexdigest(),
                passed=end < deadline and end <= now_ns() < deadline and rate_error <= 0.02 and
                       all(row["outcome"] == "ok" and row["input_status"] == 1
                           for row in normalized))


def load_accounts(path, expected_count=2):
    byte_limit = expected_count * 4096
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
                         | getattr(os, "O_NOFOLLOW", 0))
    try:
        metadata = os.fstat(descriptor)
        require(stat.S_ISREG(metadata.st_mode) and metadata.st_size <= byte_limit,
                "private_account_file")
        require(not metadata.st_mode & 0o077, "private_account_permissions")
        if hasattr(os, "getuid"):
            require(metadata.st_uid == os.getuid(), "private_account_owner")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            raw = stream.read(byte_limit + 1)
        require(len(raw) <= byte_limit, "private_account_file")
        value = json.loads(raw)
        require(isinstance(value, dict) and set(value) == {"accounts"}
                and isinstance(value["accounts"], list)
                and len(value["accounts"]) == expected_count, "private_accounts")
        accounts = value["accounts"]
        for row in accounts:
            require(isinstance(row, dict) and set(row) == {"account", "password"} and
                    isinstance(row["account"], str) and isinstance(row["password"], str)
                    and 1 <= len(row["account"].encode()) <= 128
                    and 1 <= len(row["password"].encode()) <= 256, "private_accounts")
        require(len({row["account"] for row in accounts}) == expected_count, "private_accounts")
        return accounts
    finally:
        os.close(descriptor)


class Driver:
    """Perform actual ordinary business calls; write only whitelisted outcomes."""
    def __init__(self, port, accounts, spec, recorder, now_ns=time.monotonic_ns,
                 sleep=time.sleep, peer_factory=Peer, launch_due_ns=None):
        self.port, self.accounts, self.spec, self.recorder = port, accounts, spec, recorder
        self.now_ns, self.sleep, self.peer_factory = now_ns, sleep, peer_factory
        self.peers, self.generations, self.identities = [None, None], [0, 0], [None, None]
        self.started = now_ns()
        self.deadline = self.started + spec.max_run_seconds * SECOND
        self.choice, self.plan_hash = plan(spec)
        self.windows, self.lifecycle = [], []
        self.launch_due_ns = launch_due_ns
        self.milestones = {name: [] for name in SCENARIOS}
        self.scenario_attempts = Counter()
        self.poll_index = 0

    def connect(self, bot):
        self.peers[bot] = self.peer_factory(self.port, self.deadline, self.now_ns)
        self.generations[bot] += 1

    def call(self, bot, message, payload, response, phase, decode=fields,
             action=None, due=None, seen=None):
        due = self.now_ns() if due is None else due
        seen = self.now_ns() if seen is None else seen
        peer = self.peers[bot]
        require(peer is not None and not peer.closed, "peer_unavailable")
        wire = peer.exchange(message, payload, response, self.deadline)
        decoded, input_status = None, None
        if wire.outcome == "ok":
            try:
                decoded = decode(wire.body)
                if message == 50:
                    input_status = decoded["input_status"]
                    if input_status != 1:
                        wire.outcome = "input_rejected"
            except (ProtocolError, LoadError, KeyError, TypeError, ValueError):
                wire.outcome = "invalid_business_reply"
        row = dict(phase=phase, bot=bot, connection_generation=self.generations[bot],
                   message=message, intended_due_ns=due, scheduler_seen_ns=seen,
                   **wire.observation())
        if action:
            row.update(event=action["event"], window=action["window"],
                       sequence=action["sequence"], input_status=input_status)
        if wire.outcome == "invalid_business_reply":
            peer.close()
        row["validation_completed_ns"] = self.now_ns()
        self.recorder.observe(row)
        return decoded, dict(event=action["event"] if action else None, bot=bot,
            outcome=wire.outcome, code=wire.code, input_status=input_status,
            sequence=action["sequence"] if action else None,
            send_started_ns=wire.send_started_ns, intended_due_ns=due,
            write_completed_ns=wire.write_completed_ns)

    def checked(self, *args, **kwargs):
        value, outcome = self.call(*args, **kwargs)
        require(outcome["outcome"] == "ok", "business_call_failed")
        return value

    def login(self, bot, token=None, due=None):
        credential = (blob(1, self.accounts[bot]["account"].encode()) +
                      blob(2, self.accounts[bot]["password"].encode())) if token is None else (
                      blob(2, token) + number(4, 1))
        row = self.checked(bot, 10, credential, 11, "login" if token is None else "resume",
                           due=due)
        require(scalar(row, 1) == 1 and isinstance(scalar(row, 2), bytes), "login_reply")
        value = dict(token=scalar(row, 2), player=scalar(row, 4), epoch=scalar(row, 5),
                     session=scalar(row, 6), room=scalar(row, 7), resumed=bool(scalar(row, 8)))
        require(value["player"] > 0 and value["session"] > 0 and value["epoch"] > 0,
                "login_identity")
        return value

    def status(self, bot):
        return self.checked(bot, 56, b"", 57, "room_status", managed)

    def until(self, query, predicate):
        for _ in range(self.spec.max_run_seconds * 20 + 1):
            require(self.now_ns() < self.deadline, "whole_deadline")
            value = query()
            if predicate(value):
                return value
            self.sleep(min(0.05, max(0, (self.deadline - self.now_ns()) / SECOND)))
        raise LoadError("poll_bound")

    def input(self, action, due, seen, state):
        bot, player = action["bot"], self.identities[action["bot"]]["player"]
        payload = number(1, state["snapshot"]["incarnation"]) + number(
            2, state["snapshot"]["players"][player]["epoch"]) + number(3, action["sequence"])
        payload += sint(4, action["dx"]) + sint(5, action["dy"])

        def decode(raw):
            row = fields(raw)
            snap = snapshot(scalar(row, 1))
            status = scalar(row, 2)
            require(status in range(1, 8), "input_status")
            require(snap["incarnation"] == state["snapshot"]["incarnation"]
                    and snap["room"] == state["snapshot"]["room"], "input_room")
            if status == 1:
                require(snap["players"][player]["seq"] == action["sequence"], "input_sequence")
            return dict(input_status=status)
        _, outcome = self.call(bot, 50, payload, 51, "inputs", decode, action, due, seen)
        return outcome

    def sample(self, window, state, executor):
        actions = [row for row in self.choice["inputs"] if row["window"] == window]
        origin = self.now_ns() + 100_000_000
        result = sample_window(actions, origin, self.spec.rate, self.deadline,
            lambda action, due, seen: executor.submit(self.input, action, due, seen, state),
            lambda bot: not self.peers[bot].closed, self.recorder.observe,
            self.now_ns, self.sleep)
        # Timestamps stay in JSONL; normalized outcomes have no request/session IDs.
        self.windows.append({key: value for key, value in result.items()
                             if key != "normalized_outcomes"})
        require(result["passed"], "input_window_failed")

    def orderly_detach(self, bot, purpose="cleanup"):
        started = self.now_ns()
        acknowledged = self.peers[bot].orderly_close(min(self.deadline, started + SECOND))
        self.lifecycle.append(dict(event="orderly_detach", bot=bot, purpose=purpose,
            started_ns=started, completed_ns=self.now_ns(), peer_eof=acknowledged))
        require(acknowledged, "orderly_detach")

    def journey(self):
        for index, bot in enumerate(self.choice["login_order"]):
            self.scenario_attempts["login"] += 1
            started = self.now_ns()
            if index == 0 and self.launch_due_ns is not None:
                started = self.launch_due_ns
            self.connect(bot)
            self.identities[bot] = self.login(bot, due=started)
            require(not self.identities[bot]["room"] and not self.identities[bot]["resumed"],
                    "fresh_accounts_required")
            self.milestones["login"].append(self.now_ns() - started)
        require(self.identities[0]["player"] != self.identities[1]["player"], "distinct_players")
        self.scenario_attempts["match"] += 1
        match_started = self.now_ns()
        tickets = []
        for bot in (0, 1):
            row = self.checked(bot, 40, number(1, self.choice["join_keys"][bot]), 41, "match_join")
            tickets.append(scalar(fields(scalar(row, 1)), 2))
            require(tickets[-1] > 0, "match_ticket")
        assigned = self.until(lambda: [self.checked(bot, 44, number(1, tickets[bot]), 45,
            "match_status", lambda raw: fields(scalar(fields(raw), 1))) for bot in (0, 1)],
            lambda rows: all(scalar(row, 4) == 3 and scalar(row, 13) > 0 for row in rows))
        match = scalar(assigned[0], 9)
        require(match > 0 and scalar(assigned[1], 9) == match
                and scalar(assigned[0], 13) == scalar(assigned[1], 13), "match_assignment")
        state = self.until(lambda: self.status(0), lambda row: len(row["snapshot"]["players"]) == 2)
        require(set(state["snapshot"]["players"]) == {row["player"] for row in self.identities},
                "match_roster")
        self.milestones["match"].append(self.now_ns() - match_started)
        self.scenario_attempts["battle"] += 1
        battle_started = self.now_ns()
        for bot in self.choice["login_order"]:
            player = self.identities[bot]["player"]
            payload = number(1, 1) + number(2, state["snapshot"]["incarnation"]) + number(
                3, state["snapshot"]["players"][player]["epoch"])
            self.checked(bot, 54, payload, 55, "ready", managed)
        state = self.until(lambda: self.status(0), lambda row: row["phase"] == 3)
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="arena-load") as executor:
            self.sample(0, state, executor)
            bot = self.choice["reconnect_bot"]
            old = self.identities[bot]
            previous = self.status(1 - bot)
            self.scenario_attempts["reconnect"] += 1
            reconnect_started = self.now_ns()
            self.orderly_detach(bot, "reconnect")
            self.until(lambda: self.status(1 - bot),
                       lambda row: row["members"][old["player"]]["presence"] == 2)
            self.connect(bot)
            restored = self.login(bot, old["token"])
            require(restored["resumed"] and restored["player"] == old["player"]
                    and restored["session"] == old["session"] and restored["epoch"] > old["epoch"]
                    and restored["room"] == previous["snapshot"]["room"], "resume_identity")
            self.identities[bot] = restored
            state = self.status(bot)
            require(state["snapshot"]["incarnation"] == previous["snapshot"]["incarnation"]
                    and state["snapshot"]["players"] == previous["snapshot"]["players"],
                    "resume_canonical_state")
            self.milestones["reconnect"].append(self.now_ns() - reconnect_started)
            self.sample(1, state, executor)
        final_pair = self.until(lambda: [self.status(bot) for bot in (0, 1)],
                                lambda rows: all(row["phase"] == 5 for row in rows))
        final = final_pair[1]
        require(final["played"] == final["duration"] > 0 and final["settlement"]["reason"] == 1,
                "normal_match_finish")
        results = [self.checked(bot, 58, number(1, match), 59, "settlement",
                   lambda raw: settlement(scalar(fields(raw), 1))) for bot in (0, 1)]
        require(results[0] == results[1] == final["settlement"] and
                results[0]["match"] == match and results[0]["tick"] == final["snapshot"]["tick"]
                and results[0]["checksum"] == final["snapshot"]["checksum"], "settlement_identity")
        for bot in (0, 1):
            released = self.checked(bot, 20, b"", 21, "session_state")
            require(scalar(released, 3) == 0 and
                    scalar(released, 1) == self.identities[bot]["session"] and
                    scalar(released, 2) == self.identities[bot]["player"], "room_release")
        self.milestones["battle"].append(self.now_ns() - battle_started)
        return dict(public_settlement_observed=True, final_tick=results[0]["tick"],
                    checksum=results[0]["checksum"], normal_reconnections=1)

    def run(self):
        cpu_start = time.process_time_ns()
        result = dict(passed=False, plan_sha256=self.plan_hash,
                      scope="bounded two-bot ordinary public journey; not full Day45 or Day35 acceptance")
        try:
            result.update(self.journey(), passed=True)
        except LoadError as error:
            result["reason"] = str(error)
        except (OSError, ProtocolError, KeyError, TypeError, ValueError):
            result["reason"] = "client_or_protocol_failure"
        except KeyboardInterrupt:
            result["reason"] = "interrupted"
        except Exception:
            result["reason"] = "client_failure"
        finally:
            for bot, peer in enumerate(self.peers):
                if peer is not None and not peer.closed:
                    try:
                        self.orderly_detach(bot)
                    except (OSError, TimeoutError, ProtocolError, LoadError):
                        peer.close()
                        result.update(passed=False, cleanup="orderly_close_failed")
        elapsed = max(1, self.now_ns() - self.started)
        result.update(elapsed_ns=elapsed, process_cpu_ns=time.process_time_ns() - cpu_start,
            windows=self.windows, lifecycle=self.lifecycle, samples=self.recorder.summary(),
            milestone_latency_ns=self.milestones, scenario_attempts=dict(self.scenario_attempts),
            reproducibility_scope="seeded plan only; actual outcomes are independent",
            actual_outcomes_reproducible=None,
            planned_total_inputs=self.spec.input_events,
            armed_input_events=sum(row["planned"] for row in self.windows),
            not_armed_input_events=self.spec.input_events - sum(row["planned"] for row in self.windows),
            automatic_retries=0, postgres_assets_verified=False, full_day45_acceptance=False,
            pending=["multi-bot and >=10000 operations per scenario", "HDR artifacts",
                     "load-generator CPU<60% at target rate", "full arrival-rate and zero-loss gates"])
        result["process_cpu_fraction_of_one_core"] = result["process_cpu_ns"] / elapsed
        return result


def exclusive_text(path):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
    descriptor = os.open(path, flags, 0o600)
    return os.fdopen(descriptor, "w", encoding="utf-8")


def write_latency_histograms(rows, directory, elapsed_ns, histogram_type, log_writer_type,
                             scenario_latencies=None):
    """Export recorded durations as HDR V2 logs without inventing unsent samples."""
    sent_terminal = "sent-terminal"
    sent_reply = "sent-reply"
    due_reply = "due-reply"
    phase_metrics = {phase: f"{phase}-due-reply" for phase in PHASES}
    scenario_metrics = {name: f"scenario-{name}" for name in scenario_latencies or ()}
    series = (sent_terminal, sent_reply, due_reply, *phase_metrics.values(), *scenario_metrics.values())
    histograms = {}

    def record(name, latency):
        require(0 <= latency <= HDR_MAX_LATENCY_NS, "hdr_latency_bound")
        if name not in histograms:
            histograms[name] = histogram_type(1, HDR_MAX_LATENCY_NS, HDR_SIGNIFICANT_DIGITS)
        require(histograms[name].record_value(latency), "hdr_value_rejected")

    for row in rows:
        sent = row.get("send_started_ns")
        if sent is None:
            continue
        record(sent_terminal, row["terminal_ns"] - sent)
        reply = row.get("reply_received_ns")
        if reply is not None:
            latency = reply - row["intended_due_ns"]
            record(sent_reply, reply - sent)
            record(due_reply, latency)
            record(phase_metrics[row["phase"]], latency)

    for name, metric in scenario_metrics.items():
        for latency in scenario_latencies[name]:
            record(metric, latency)

    directory.mkdir(mode=0o700)
    manifest = {}
    for name in series:
        histogram = histograms.get(name)
        if histogram is None:
            manifest[name] = {"count": 0, "path": None}
            continue
        filename = name + ".hlog"
        with exclusive_text(directory / filename) as stream:
            writer = log_writer_type(stream)
            writer.output_log_format_version()
            writer.output_comment("Histogram values are nanoseconds. Interval starts at client launch.")
            writer.output_legend()
            writer.output_interval_histogram(histogram, end_time_stamp_sec=elapsed_ns / SECOND)
            stream.flush()
            os.fsync(stream.fileno())
        manifest[name] = {"count": histogram.get_total_count(), "path": f"{directory.name}/{filename}"}
    return dict(format="HdrHistogram log 1.2, V2 payload", unit="ns",
                significant_digits=HDR_SIGNIFICANT_DIGITS, series=manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--accounts-file", type=Path, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--input-events", type=int, default=20)
    parser.add_argument("--rate", type=int, default=20)
    parser.add_argument("--max-run-seconds", type=int, default=60)
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--hdr", action="store_true",
                        help="export HDR latency logs with tools/load/requirements-hdr.txt")
    args = parser.parse_args()
    if args.hdr:
        try:
            from hdrh.histogram import HdrHistogram
            from hdrh.log import HistogramLogWriter
        except ImportError:
            print(canonical(dict(passed=False, reason="hdr_dependency_missing")))
            return 2
    try:
        require(1 <= args.port <= 65535, "port_bound")
        spec = Spec(args.seed, args.input_events, args.rate, args.max_run_seconds)
        accounts = load_accounts(args.accounts_file)
        args.report_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
        choices, digest = plan(spec)
        with exclusive_text(args.report_dir / "plan.json") as output:
            output.write(canonical(dict(plan=choices, sha256=digest)) + "\n")
        with exclusive_text(args.report_dir / "requests.jsonl") as output:
            result = Driver(args.port, accounts, spec, Recorder(output)).run()
            output.flush()
            os.fsync(output.fileno())
        if args.hdr:
            try:
                with (args.report_dir / "requests.jsonl").open(encoding="utf-8") as source:
                    result["hdr"] = write_latency_histograms(
                        (json.loads(line) for line in source), args.report_dir / "hdr",
                        result["elapsed_ns"], HdrHistogram, HistogramLogWriter)
            except (LoadError, OSError, ValueError, KeyError, TypeError):
                result.update(passed=False, hdr={"error": "hdr_export_failed"})
            else:
                result["pending"].remove("HDR artifacts")
        with exclusive_text(args.report_dir / "summary.json") as output:
            output.write(json.dumps(result, sort_keys=True, indent=2, allow_nan=False) + "\n")
            output.flush()
            os.fsync(output.fileno())
        print(canonical(result))
        return 0 if result["passed"] else 1
    except (LoadError, OSError, ValueError, KeyError, TypeError):
        print(canonical(dict(passed=False, reason="configuration_or_artifact_failure")))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
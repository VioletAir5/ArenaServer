"""Tiny ordinary unit checks: no sockets, services, subprocesses or faults."""
import argparse
from collections import Counter
from concurrent.futures import Future
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "load"))
from BusinessCohortLoad import inspect_requests, make_plan, schedule
from BusinessLoad import (Choices, HDR_MAX_LATENCY_NS, LoadError, Recorder, Spec, canonical, percentiles,
                          plan, sample_window, wait_until, write_latency_histograms)
from BusinessProtocol import MAGIC, Peer, WireResult, fields, scalar


class Clock:
    def __init__(self):
        self.value = 5_000_000_000

    def now(self):
        return self.value

    def sleep(self, seconds):
        self.value += round(seconds * 1_000_000_000)


class BusinessLoadNormalTest(unittest.TestCase):
    def test_versioned_choice_generator_has_independent_golden_values(self):
        rng = Choices(0)
        self.assertEqual([rng.next(), rng.next()],
                         [0xE220A8397B1DCDAF, 0x6E789E6AA1B965F4])

    def test_same_seed_plan_is_identical_and_sequence_is_per_bot(self):
        first, digest = plan(Spec(seed=91, input_events=12, rate=7))
        second, again = plan(Spec(seed=91, input_events=12, rate=7))
        self.assertEqual(canonical(first), canonical(second))
        self.assertEqual(digest, again)
        self.assertNotEqual(digest, plan(Spec(seed=92, input_events=12, rate=7))[1])
        self.assertEqual([row["sequence"] for row in first["inputs"] if row["bot"] == 0],
                         list(range(1, 7)))
        self.assertEqual([row["offset_ns"] for row in first["inputs"][:4]],
                         [0, 142857142, 285714285, 428571428])

    def test_cohorts_use_stable_slots_and_account_for_busy_and_late_arrivals(self):
        period = 150_000_000
        spec = Spec(seed=331)
        plan = make_plan(spec, 5, period)
        self.assertEqual(plan, make_plan(spec, 5, period))
        self.assertEqual(len({row["seed"] for row in plan["arrivals"]}), 5)
        clock, submitted = Clock(), []
        origin = clock.now() + period

        def submit(entry, due):
            submitted.append((entry["cohort"], due))
            task = Future()
            task.set_result(dict(state="passed"))
            if entry["cohort"] == 0:
                class Held:
                    def done(self):
                        return clock.now() >= origin + 2 * period

                    def result(self):
                        return task.result()

                return Held()
            return task

        def sleep(delay):
            clock.sleep(delay)
            if clock.now() == origin + 3 * period:
                clock.sleep(period / 1_000_000_000)

        rows = list(schedule(plan["arrivals"], origin, period, 1, submit, clock.now, sleep))
        by_id = {row["cohort"]: row for row in rows}
        self.assertEqual(len(rows), 5)
        self.assertEqual([by_id[index]["state"] for index in range(5)],
                         ["passed", "not_launched_busy", "passed", "not_launched_late", "passed"])
        self.assertEqual(submitted, [(index, origin + index * period) for index in (0, 2, 4)])

    def test_scaled_sample_reconciliation_detects_missing_or_duplicate_events(self):
        first, second = (dict(phase="inputs", event=index) for index in range(2))
        terminal = [dict(cohort=0, result=dict(samples=dict(rows=2), armed_input_events=2)),
                    dict(cohort=1, state="not_launched_busy")]
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            (base / "0").mkdir()
            trace = base / "0" / "requests.jsonl"
            trace.write_text(canonical(first) + "\n" + canonical(second) + "\n")
            counts = Counter()
            self.assertEqual(list(inspect_requests(base, terminal, 2, counts)), [first, second])
            self.assertEqual(counts, dict(physical_rows=2, inputs_sampled=2, inputs_not_armed=2))
            for lines in ((first,), (first, first)):
                trace.write_text("".join(canonical(row) + "\n" for row in lines))
                with self.assertRaises(LoadError):
                    list(inspect_requests(base, terminal, 2, Counter()))

    def sample(self, response_status=1, slow=False):
        spec = Spec(seed=14, input_events=8, rate=7)
        choices, _ = plan(spec)
        actions = choices["inputs"][:4]
        clock, observed, submissions = Clock(), [], []
        origin = clock.now() + 100_000_000

        class Held:
            def __init__(self, outcome):
                self.outcome = outcome

            def done(self):
                return False

            def result(self):
                return self.outcome

        def submit(action, due, seen):
            submissions.append((action["event"], due, seen))
            outcome = dict(event=action["event"], bot=action["bot"], outcome="ok",
                           code=0, input_status=response_status, sequence=action["sequence"],
                           send_started_ns=seen + 100, write_completed_ns=seen + 200,
                           intended_due_ns=due)
            if slow:
                return Held(outcome)
            ready = Future()
            ready.set_result(outcome)
            return ready

        value = sample_window(actions, origin, 7, origin + 10_000_000_000,
                              submit, lambda _: True, observed.append,
                              clock.now, clock.sleep)
        return value, observed, submissions

    def test_wait_never_sleeps_with_a_negative_delay_when_clock_crosses_due(self):
        now = iter((100, 101, 102, 103)).__next__
        def sleep(delay):
            self.assertGreater(delay, 0)

        wait_until(101, 200, now, sleep)

    def test_fixed_due_times_do_not_move_when_dispatch_completes(self):
        value, refused, submissions = self.sample()
        self.assertTrue(value["passed"])
        self.assertEqual(refused, [])
        origin = value["origin_ns"]
        self.assertEqual([row[1] - origin for row in submissions],
                         [0, 142857142, 285714285, 428571428])
        self.assertEqual(value["send_attempts"], 4)
        self.assertEqual(value["frame_writes_in_window"], 4)
        self.assertEqual(value["arrival_rate_error_fraction"], 0)
        self.assertEqual(value["maximum_dispatch_lag_ns"], 100)

    def test_actual_outcomes_are_separate_from_same_seed_choices(self):
        ordinary, _, _ = self.sample(1)
        rejected, _, _ = self.sample(3)
        self.assertTrue(ordinary["passed"])
        self.assertFalse(rejected["passed"])
        self.assertNotEqual(ordinary["normalized_outcomes_sha256"],
                            rejected["normalized_outcomes_sha256"])

    def test_bounded_peer_admission_records_every_unsent_event(self):
        result, observed, submitted = self.sample(slow=True)
        self.assertFalse(result["passed"])
        self.assertEqual(len(submitted), 2)
        self.assertEqual(len(observed), 2)
        self.assertEqual(result["planned"], len(submitted) + len(observed))
        self.assertEqual({row["event"] for row in observed} | {row[0] for row in submitted},
                         {0, 1, 2, 3})
        self.assertTrue(all(row["outcome"] == "not_sent_busy" for row in observed))
        self.assertTrue(all(row["send_started_ns"] is None for row in observed))

    def test_terminal_and_reply_latencies_include_business_errors_without_payload(self):
        stream = io.StringIO()
        recorder = Recorder(stream)
        wire = WireResult(7, 110, request_started_ns=100,
                          write_completed_ns=115, reply_received_ns=160,
                          terminal_ns=170, outcome="business_error", code=1005,
                          body=b"PRIVATE-RESPONSE-BYTES")
        recorder.observe(dict(phase="inputs", intended_due_ns=90, **wire.observation()))
        self.assertNotIn("PRIVATE-RESPONSE-BYTES", stream.getvalue())
        self.assertEqual(json.loads(stream.getvalue())["code"], 1005)
        summary = recorder.summary()
        self.assertEqual(summary["all_sent_terminal_ns"]["p99"], 60)
        self.assertEqual(summary["all_received_reply_ns"]["p99"], 50)
        self.assertEqual(summary["intended_due_to_reply_ns"]["p99"], 70)
        self.assertEqual(percentiles([])["p99"], None)

    def test_hdr_logs_count_replies_timeouts_and_skipped_sends(self):
        try:
            from hdrh.histogram import HdrHistogram
            from hdrh.log import HistogramLogReader, HistogramLogWriter
        except ImportError:
            self.skipTest("optional load export dependency is unavailable")
        rows = [
            dict(phase="login", outcome="business_error", intended_due_ns=10,
                 send_started_ns=20, reply_received_ns=70, terminal_ns=75),
            dict(phase="match_join", outcome="transport_timeout", intended_due_ns=200,
                 send_started_ns=220, reply_received_ns=None, terminal_ns=330),
            dict(phase="resume", outcome="ok", intended_due_ns=500, send_started_ns=600,
                 reply_received_ns=640, terminal_ns=650),
            dict(phase="inputs", outcome="not_sent_busy", intended_due_ns=800,
                 send_started_ns=None, reply_received_ns=None, terminal_ns=805),
        ]
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp)
            manifest = write_latency_histograms(
                iter(rows), parent / "hdr", 1_000_000_000, HdrHistogram, HistogramLogWriter)
            self.assertEqual(manifest["unit"], "ns")
            for name, values in {
                "sent-terminal": [50, 55, 110],
                "sent-reply": [40, 50],
                "due-reply": [60, 140],
                "login-due-reply": [60],
                "resume-due-reply": [140],
            }.items():
                series = manifest["series"][name]
                self.assertEqual(series["count"], len(values))
                log_path = parent / series["path"]
                self.assertEqual(log_path.stat().st_mode & 0o777, 0o600)
                reference = HdrHistogram(1, HDR_MAX_LATENCY_NS, 3)
                reader = HistogramLogReader(str(log_path), reference)
                try:
                    histogram = reader.get_next_interval_histogram()
                    self.assertIsNotNone(histogram)
                    self.assertEqual(histogram.get_total_count(), len(values))
                    self.assertEqual(histogram.get_min_value(), values[0])
                    self.assertEqual(histogram.get_max_value(), values[-1])
                    self.assertIsNone(reader.get_next_interval_histogram())
                finally:
                    reader.close()
            for phase in ("match_join", "inputs"):
                self.assertEqual(manifest["series"][f"{phase}-due-reply"],
                                 {"count": 0, "path": None})

    def test_ordinary_fragmented_reply_preserves_literal_public_wire_contract(self):
        # Literal Ping reply: Envelope request_id=1/msg_id=13/Pong nonce=7.
        body = bytes.fromhex("0801200d6a020807")
        reply = struct.pack("!IIHIB", MAGIC, len(body) + 7, 2, 7, 1) + body

        class Socket:
            def __init__(self):
                self.incoming, self.outgoing = bytearray(reply), b""

            def settimeout(self, _):
                pass

            def sendall(self, value):
                self.outgoing += value

            def recv(self, size):
                count = min(size, 2)
                value = bytes(self.incoming[:count])
                del self.incoming[:count]
                return value

            def close(self):
                pass

        clock = Clock()
        peer = Peer.__new__(Peer)
        peer.socket, peer.request_id, peer.closed, peer.now_ns = Socket(), 0, False, clock.now
        value = peer.exchange(12, bytes.fromhex("0807"), 13, clock.now() + 1_000_000_000)
        self.assertEqual(value.outcome, "ok")
        self.assertEqual(scalar(fields(value.body), 1), 7)
        self.assertEqual(peer.socket.outgoing,
                         bytes.fromhex("4152454e0000000f000100000007010801200c62020807"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BusinessLoadNormalTest)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    report = dict(passed=result.wasSuccessful(), cases=result.testsRun,
                  failures=len(result.failures), errors=len(result.errors),
                  skipped=len(result.skipped),
                  scope="pure normal choices, clocks, outcomes and public framing; no network")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, sort_keys=True) + "\n")
    print(json.dumps(report, sort_keys=True))
    raise SystemExit(0 if result.wasSuccessful() else 1)
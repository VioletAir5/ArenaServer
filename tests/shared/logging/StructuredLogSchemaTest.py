#!/usr/bin/env python3
"""Independently parse actual C++ witnesses and test Python's typed boundary."""
import argparse
import dataclasses
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path
import re
import sys
import unittest
import xml.etree.ElementTree as ET

CATALOG = (
    ("OK", "info", "never", False),
    ("INVALID_ARGUMENT", "warning", "explicit_only", False),
    ("NOT_FOUND", "info", "explicit_only", False),
    ("UNAVAILABLE", "warning", "explicit_only", False),
    ("OVERLOADED", "warning", "explicit_only", False),
    ("DEADLINE_EXCEEDED", "warning", "explicit_only", False),
    ("CANCELLED", "info", "explicit_only", False),
    ("CONFLICT", "warning", "explicit_only", False),
    ("INTERNAL", "error", "explicit_only", True),
    ("OUTCOME_UNKNOWN", "critical", "never", True),
    ("UNAUTHENTICATED", "warning", "explicit_only", False),
    ("INCOMPATIBLE_VERSION", "error", "never", True),
    ("CALL_CYCLE", "error", "never", True),
)
BASE_FIELDS = {
    "schema_version", "service", "event", "operation", "request_id",
    "rpc_request_id", "trace_id", "player_hash", "error_code", "error_name",
    "severity", "retryability", "retryable", "timestamp_unix_ms", "duration_ns",
}
COUNTERS = {"seen", "emitted", "suppressed", "dropped", "pending"}
SERVICES = {"gateway", "lobby", "room", "storage", "auth", "match"}
EVENTS = {"rpc_request", "rpc_result", "lifecycle", "diagnostic", "error_summary", "public_result"}
OPERATIONS = {"rpc", "connection", "process", "persistence"}
MAX_U64 = (1 << 64) - 1
MODULE = None
WITNESSES = {}
REPOSITORY = None


def no_duplicates(pairs):
    output = {}
    for key, value in pairs:
        if key in output:
            raise ValueError("duplicate JSON field")
        output[key] = value
    return output


def no_constant(_):
    raise ValueError("non-JSON numeric constant")


def parse_json(raw):
    return json.loads(raw.decode("utf-8", "strict"), object_pairs_hook=no_duplicates,
                      parse_constant=no_constant)


def u64(value):
    return type(value) is int and 0 <= value <= MAX_U64


def validate_record(raw):
    """Strict test artifact scanner; not a production redaction claim."""
    if not raw.endswith(b"\n") or raw.count(b"\n") != 1 or len(raw) > 4096:
        raise ValueError("invalid NDJSON frame")
    value = parse_json(raw)
    if type(value) is not dict:
        raise ValueError("record is not an object")
    summary = value.get("event") == "error_summary"
    public = value.get("event") == "public_result"
    extra = {"totals", "errors"} if summary else set()
    if public:
        extra = {"public_request_id", "public_message_id", "public_error_code"}
    if set(value) != BASE_FIELDS | extra:
        raise ValueError("unexpected log fields")
    if value["schema_version"] != 1 or type(value["schema_version"]) is not int:
        raise ValueError("unsupported schema")
    if any(type(value[key]) is not str for key in ("service", "event", "operation", "error_name", "severity", "retryability")):
        raise ValueError("invalid string field")
    if value["service"] not in SERVICES or value["event"] not in EVENTS or value["operation"] not in OPERATIONS:
        raise ValueError("invalid finite enum")
    for key in ("request_id", "rpc_request_id", "timestamp_unix_ms", "duration_ns"):
        if not u64(value[key]):
            raise ValueError("invalid unsigned field")
    if not value["request_id"]:
        raise ValueError("missing root identity")
    trace = value["trace_id"]
    if type(trace) is not str or not re.fullmatch(r"trace-[0-9a-f]{16}-[0-9a-f]{16}-[0-9a-f]{16}", trace):
        raise ValueError("invalid public trace")
    if int(trace[6:22], 16) == 0 and int(trace[23:39], 16) == 0:
        raise ValueError("missing public process nonce")
    if int(trace[-16:], 16) != value["request_id"]:
        raise ValueError("trace root mismatch")
    digest = value["player_hash"]
    if digest is not None and (type(digest) is not str or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise ValueError("not a keyed player pseudonym")
    code = value["error_code"]
    if type(code) is not int or not 0 <= code < len(CATALOG):
        raise ValueError("unknown error code")
    name, severity, retryability, _ = CATALOG[code]
    if (value["error_name"], value["severity"], value["retryability"]) != (name, severity, retryability):
        raise ValueError("catalog mismatch")
    if type(value["retryable"]) is not bool or (retryability == "never" and value["retryable"]):
        raise ValueError("invalid peer retry hint")
    if public:
        if (value["service"] != "gateway" or value["operation"] != "connection" or
                value["rpc_request_id"] or not all(u64(value[name]) for name in extra) or
                value["public_message_id"] >= 1 << 32 or value["public_error_code"] >= 1 << 32):
            raise ValueError("invalid public result metadata")
    if summary:
        if code != 0 or type(value["totals"]) is not dict or set(value["totals"]) != COUNTERS:
            raise ValueError("invalid summary totals")
        if type(value["errors"]) is not list or len(value["errors"]) != 13:
            raise ValueError("unbounded summary cardinality")
        for counter in (value["totals"], *value["errors"]):
            allowed = COUNTERS if counter is value["totals"] else COUNTERS | {"code"}
            if type(counter) is not dict or set(counter) != allowed:
                raise ValueError("invalid counter fields")
            if not all(u64(counter[key]) for key in COUNTERS):
                raise ValueError("invalid counters")
            if counter["seen"] != sum(counter[key] for key in ("emitted", "suppressed", "dropped", "pending")):
                raise ValueError("finite witness conservation failed")
        if any(type(entry["code"]) is not int or entry["code"] != index
               for index, entry in enumerate(value["errors"])):
            raise ValueError("summary code set mismatch")
    return value


def witness(name):
    if name not in WITNESSES:
        raise AssertionError("missing actual C++ witness: " + name)
    return bytes.fromhex(WITNESSES[name])


def event(request=17, status=0, **changes):
    value = MODULE.TypedEvent(request_id=request, rpc_request_id=request + 1,
        trace=MODULE.make_trace_id(0x1122334455667788, 0x8877665544332211, request),
        status=status, timestamp_unix_ms=1700000000123, duration_ns=1234567)
    return dataclasses.replace(value, **changes)


def conserved(test, value):
    test.assertFalse(value.counter_overflow)
    for row in (value, *value.codes):
        test.assertEqual(row.seen, row.emitted + row.suppressed + row.dropped + row.pending)


class ActualCppContract(unittest.TestCase):
    def test_wire_status_catalog_and_python_encoder_match_actual_cpp(self):
        source = (REPOSITORY / "shared/proto/rpc.proto").read_text()
        body = re.search(r"enum\s+Status\s*\{([^}]+)\}", source).group(1)
        statuses = [(name, int(code)) for name, code in re.findall(r"(\w+)\s*=\s*(\d+)\s*;", body)]
        self.assertEqual(statuses, [(row[0], n) for n, row in enumerate(CATALOG)])
        for code, expected in enumerate(CATALOG):
            with self.subTest(code=code):
                row = validate_record(witness(f"catalog_{code}_json_hex"))
                self.assertEqual(row["error_name"], expected[0])
                self.assertEqual(row["retryable"], expected[2] == "explicit_only")
                descriptor = MODULE.describe_rpc_status(code)
                self.assertEqual((descriptor.name, descriptor.severity, descriptor.retryability, descriptor.preserve_first), expected)
                self.assertEqual(row, validate_record(MODULE.encode(MODULE.Service.Lobby,
                    event(100 + code, code, retryable_hint=True))))
        self.assertIsNone(MODULE.describe_rpc_status(13))
        self.assertFalse(validate_record(witness("catalog_9_json_hex"))["retryable"])

    def test_every_actual_event_and_ndjson_witness_obeys_strict_schema(self):
        count = 0
        for name in WITNESSES:
            if name.endswith("_ndjson_hex"):
                lines = witness(name).splitlines(keepends=True)
                self.assertTrue(lines)
            elif name.endswith("_json_hex") and not name.startswith("escape_"):
                lines = [witness(name)]
            else:
                continue
            for line in lines:
                validate_record(line)
                count += 1
        self.assertGreaterEqual(count, 50)
        self.assertEqual(validate_record(witness("numeric_boundary_json_hex"))["request_id"], MAX_U64)
        self.assertEqual(validate_record(witness("numeric_boundary_json_hex"))["duration_ns"], MAX_U64)

    def test_actual_utf8_and_escaping_roundtrip_with_independent_json_parser(self):
        cases = sorted(name for name in WITNESSES if name.startswith("escape_") and name.endswith("_input_hex"))
        self.assertEqual(len(cases), 70)
        for name in cases:
            with self.subTest(name=name):
                raw = witness(name)
                encoded = witness(name.replace("_input_hex", "_json_hex"))
                self.assertLessEqual(len(raw), 96)
                self.assertEqual(parse_json(encoded), raw.decode("utf-8", "strict"))
                self.assertEqual(parse_json(MODULE.json_string(raw)), raw.decode("utf-8", "strict"))

    def test_actual_player_pseudonyms_use_domain_and_big_endian_u64_without_raw_canaries(self):
        all_canaries = [witness(f"privacy_{n}_key_hex") for n in range(3)]
        outputs = []
        for n in range(3):
            key = all_canaries[n]
            raw_player = int(WITNESSES[f"privacy_{n}_player"])
            output = witness(f"privacy_{n}_json_hex")
            digest = hmac.new(key, b"arena-player-log-v1:" + raw_player.to_bytes(8, "big"), hashlib.sha256).hexdigest()
            value = validate_record(output)
            self.assertEqual(value["player_hash"], digest)
            hasher = MODULE.PlayerHasher(key)
            self.assertEqual(hasher.hash(raw_player).view(), digest)
            self.assertEqual(hasher.hash(raw_player).view(), hasher.hash(raw_player).view())
            self.assertNotEqual(hasher.hash(raw_player - 1).view(), digest)
            for secret in all_canaries:
                self.assertNotIn(secret, output)
            self.assertNotIn(str(raw_player).encode(), output)
            outputs.append(digest)
            hasher.close()
            with self.assertRaises(MODULE.LogError):
                hasher.hash(raw_player)
        self.assertEqual(len(set(outputs)), 3)

    def test_actual_summary_has_fixed_code_set_and_real_pre_summary_counts(self):
        summary = validate_record(witness("summary_json_hex"))
        self.assertEqual(len(summary["errors"]), 13)
        for code, row in enumerate(summary["errors"]):
            self.assertEqual(row["seen"], int(WITNESSES[f"summary_seen_{code}"]))
        self.assertEqual(WITNESSES["sink_down_written"], "0")
        self.assertGreater(int(WITNESSES["sink_down_pending"]), 0)
        self.assertEqual(int(WITNESSES["sink_down_unwritten_critical"]), 4)

    def test_scanner_rejects_unknown_sensitive_fields_duplicates_and_type_confusion(self):
        valid = validate_record(witness("privacy_0_json_hex"))
        for name in ("token", "dsn", "key", "raw_player_id", "payload", "sql", "message"):
            value = dict(valid, **{name: "PRIVATE_CANARY_37"})
            with self.assertRaises(ValueError):
                validate_record((json.dumps(value) + "\n").encode())
        for field, value in (("request_id", True), ("duration_ns", -1), ("error_code", 13),
                             ("player_hash", "123456789"), ("retryable", "false"), ("service", [])):
            changed = dict(valid, **{field: value})
            with self.assertRaises(ValueError):
                validate_record((json.dumps(changed) + "\n").encode())
        summary = validate_record(witness("summary_json_hex"))
        summary["errors"][1]["code"] = True
        with self.assertRaises(ValueError):
            validate_record((json.dumps(summary) + "\n").encode())
        with self.assertRaises(ValueError):
            parse_json(b'{"x":1,"x":2}')
        with self.assertRaises(ValueError):
            parse_json(b'{"x":NaN}')
        with self.assertRaises((ValueError, UnicodeError)):
            validate_record(b'\xff\n')


class PythonTypedBoundary(unittest.TestCase):
    def test_no_arbitrary_secret_fields_or_hash_trace_string_constructors(self):
        for forbidden in ("token", "method", "message", "payload", "player_id", "sql"):
            with self.assertRaises(TypeError):
                MODULE.TypedEvent(**{forbidden: "PRIVATE_CANARY37"})
        with self.assertRaises(TypeError):
            MODULE.TraceId("PRIVATE_CANARY37")
        with self.assertRaises(TypeError):
            MODULE.PlayerHash("0" * 64)
        for changed in ({"player_hash": "a" * 64}, {"trace": "PRIVATE_CANARY37"}, {"request_id": True},
                        {"request_id": 0}, {"status": 13}, {"duration_ns": MAX_U64 + 1}):
            with self.assertRaises(MODULE.LogError):
                MODULE.encode(MODULE.Service.Gateway, event(**changed))
        with self.assertRaises(MODULE.LogError):
            MODULE.encode(MODULE.Service.Gateway, {"token": "PRIVATE_CANARY37"})

    def test_json_utility_rejects_bad_utf8_and_oversized_bytes_without_becoming_a_redactor(self):
        for value in (b"\x80", b"\xc0\xaf", b"\xed\xa0\x80", b"\xf4\x90\x80\x80", "\ud800"):
            with self.assertRaises(MODULE.LogError) as error:
                MODULE.json_string(value)
            self.assertEqual(error.exception.category, MODULE.EncodeError.InvalidUtf8)
        with self.assertRaises(MODULE.LogError) as error:
            MODULE.json_string(b"a" * 97)
        self.assertEqual(error.exception.category, MODULE.EncodeError.TooLarge)
        # This primitive deliberately roundtrips text; it is not a logger field.
        self.assertEqual(parse_json(MODULE.json_string("TOKEN_CANARY37")), "TOKEN_CANARY37")

    def test_sampling_queue_critical_and_summary_accounting_are_finite(self):
        output = []
        def write(data):
            output.append(data)
            return MODULE.WriteResult(len(data), MODULE.WriteState.Progress)
        log = MODULE.StructuredLog(MODULE.Config(MODULE.Service.Lobby, 2, 1), write)
        for n in range(260):
            log.emit(event(1 + n, n % 13))
        before = log.stats()
        conserved(self, before)
        self.assertEqual(before.seen, 260)
        self.assertEqual(len(before.codes), 13)
        self.assertEqual(before.pending_critical, 4)
        self.assertLessEqual(before.pending, 6)
        log.drain(4096)
        conserved(self, log.stats())
        self.assertEqual(log.stats().pending, 0)
        self.assertEqual(log.stats().records_written, len(output))
        for record in output:
            validate_record(record)
        previous = log.stats()
        self.assertEqual(log.emit(event(1000, kind=MODULE.Kind.ErrorSummary)), MODULE.EmitResult.Queued)
        self.assertEqual(log.drain().records, 1)
        self.assertEqual(log.stats().seen, previous.seen + 1)
        self.assertEqual(log.stats().emitted, previous.emitted + 1)
        validate_record(output[-1])

    def test_partial_would_block_and_recursion_preserve_progress(self):
        output = bytearray()
        calls = 0
        log = None
        def write(data):
            nonlocal calls
            calls += 1
            self.assertEqual(log.emit(event(100 + calls, 9)), MODULE.EmitResult.Recursive)
            if calls == 2:
                return MODULE.WriteResult(0, MODULE.WriteState.WouldBlock)
            consumed = min(7, len(data))
            output.extend(data[:consumed])
            return MODULE.WriteResult(consumed, MODULE.WriteState.Progress)
        log = MODULE.StructuredLog(MODULE.Config(MODULE.Service.Auth, 1, 1), write)
        value = event()
        self.assertEqual(log.emit(value), MODULE.EmitResult.Queued)
        self.assertEqual(log.drain(1).records, 0)
        self.assertTrue(log.drain().stalled)
        self.assertEqual(len(output), 7)
        self.assertEqual(log.drain(4096).records, 1)
        self.assertEqual(bytes(output), MODULE.encode(MODULE.Service.Auth, value))
        self.assertEqual(log.stats().recursive, calls)
        self.assertEqual(log.stats().pending_critical, 0)
        conserved(self, log.stats())

    def test_permanent_sink_down_reports_unwritten_critical_and_never_promises_durability(self):
        calls = 0
        secret = "postgresql://EXCEPTION_CANARY37:secret@db/private"
        def write(_):
            nonlocal calls
            calls += 1
            raise RuntimeError(secret)
        log = MODULE.StructuredLog(MODULE.Config(MODULE.Service.Room, 1, 1), write)
        self.assertEqual(log.emit(event(1)), MODULE.EmitResult.Queued)
        self.assertEqual(log.emit(event(2, 9)), MODULE.EmitResult.Queued)
        self.assertTrue(log.drain(64).failed)
        self.assertEqual(calls, 1)
        log.close()
        self.assertEqual(log.emit(event(3, 9)), MODULE.EmitResult.Closed)
        stats = log.stats()
        conserved(self, stats)
        self.assertFalse(stats.healthy)
        self.assertFalse(stats.accepting)
        self.assertGreater(stats.pending, 0)
        self.assertEqual(stats.pending_critical, 1)
        self.assertEqual(stats.records_written, 0)
        self.assertEqual(stats.sink_failures, 1)
        self.assertEqual(calls, 1)


def main():
    global MODULE, WITNESSES, REPOSITORY
    parser = argparse.ArgumentParser()
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument("--xml", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    REPOSITORY = args.repository_root.resolve()
    source = REPOSITORY / "shared/runtime/structured_log.py"
    spec = importlib.util.spec_from_file_location("arena_structured_log_contract", source)
    MODULE = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = MODULE
    spec.loader.exec_module(MODULE)
    xml_bytes = args.xml.read_bytes()
    tree = ET.fromstring(xml_bytes)
    cases = tree.findall(".//testcase")
    if len(cases) != 16 or tree.findall(".//failure") or tree.findall(".//error") or tree.findall(".//skipped"):
        raise RuntimeError("actual complete successful 16-case C++ XML is required")
    for prop in tree.findall(".//properties/property"):
        if prop.attrib["name"] in WITNESSES:
            raise RuntimeError("duplicate C++ witness name")
        WITNESSES[prop.attrib["name"]] = prop.attrib["value"]
    if not WITNESSES:
        raise RuntimeError("C++ witnesses are required")
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps({
        "status": "PASS" if result.wasSuccessful() else "FAILED_PRESERVED",
        "cpp_unique_cases": len(cases), "python_tests_run": result.testsRun,
        "failures": len(result.failures), "errors": len(result.errors), "skipped": len(result.skipped),
        "cpp_xml_sha256": hashlib.sha256(xml_bytes).hexdigest(),
        "python_module_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "witness_properties": len(WITNESSES), "business_integration": False,
        "scope": "Foundation module only; existing service logs/context/FD adapters and full-chain scans are not verified.",
    }, indent=2) + "\n")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())

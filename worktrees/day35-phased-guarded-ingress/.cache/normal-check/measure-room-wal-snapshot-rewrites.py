from collections import Counter
from pathlib import Path
import hashlib
import json
import struct
import sys
import zlib

prefix = b"room-directory/room/"
read_u32 = struct.Struct(">I")
mutation_header = struct.Struct(">BII")
record_header = struct.Struct(">4sIQII")
splice_header = struct.Struct(">III")


def varint(data, offset):
    value = 0
    for shift in range(0, 70, 7):
        byte = data[offset]
        value |= (byte & 127) << shift
        offset += 1
        if byte < 128:
            return value, offset
    raise ValueError("invalid protobuf varint")


def receipt_rows(value):
    rows = set()
    offset = 0
    while offset < len(value):
        start = offset
        tag, offset = varint(value, offset)
        field, wire_type = divmod(tag, 8)
        if wire_type == 0:
            _, offset = varint(value, offset)
        elif wire_type == 2:
            length, offset = varint(value, offset)
            offset += length
            assert offset <= len(value)
            if field == 11:
                rows.add(value[start:offset])
        else:
            raise ValueError("unexpected room wire type")
    assert offset == len(value)
    return rows


def equal_prefix(left, right):
    start, end = 0, min(len(left), len(right))
    while start < end:
        middle = (start + end + 1) // 2
        if left[:middle] == right[:middle]:
            start = middle
        else:
            end = middle - 1
    return start


def measure(report_path):
    report_raw = report_path.read_bytes()
    report = json.loads(report_raw)
    candidate = report["candidate"]
    proof = Path(candidate["evidence"]["path"])
    raw = proof.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == candidate["evidence"]["sha256"]
    evidence = json.loads(raw)
    assert evidence["controller_reaped"] and evidence["controller_birth_remaining"] is None
    assert candidate["owned_fixture_reaped"]
    path = Path(evidence["root"]) / "state/lobby/authority.wal"
    tally = Counter()
    previous = {}
    rows = {}
    digest = hashlib.sha256()
    live_bytes = 0
    with path.open("rb") as stream:
        head = stream.read(8)
        assert head in (b"ARLOBBY1", b"ARLOBBY2")
        info = head + stream.read(20 if head == b"ARLOBBY2" else 8)
        digest.update(info)
        offset = len(info)
        checkpoint, frames = struct.unpack_from(">QI", info, 12) if head == b"ARLOBBY2" else (0, 0)
        if frames:
            assert zlib.crc32(info[:24]) == read_u32.unpack_from(info, 24)[0]
        last = checkpoint
        while header := stream.read(record_header.size):
            magic, body_bytes, revision, crc, header_crc = record_header.unpack(header)
            was_checkpoint = frames > 0
            expected_splices = {b"KVTX": 0, b"KVSP": 1, b"KVDS": 2, b"KVMS": 3}[magic]
            assert zlib.crc32(header[:20]) == header_crc
            if was_checkpoint:
                assert last == revision and not expected_splices
                frames -= 1
            else:
                assert revision == last + 1
                last = revision
            body = stream.read(body_bytes)
            assert len(body) == body_bytes and zlib.crc32(body) == crc
            offset += len(header) + len(body)
            digest.update(header); digest.update(body)
            if magic == b"KVMS":
                assert len(body) >= 8
                expected_splices = read_u32.unpack_from(body, len(body) - 4)[0]
                assert expected_splices >= 3
                body = body[:-4]
            count = read_u32.unpack_from(body)[0]
            assert expected_splices <= count
            assert 0 < count <= 65536
            at = 4
            frame = Counter()
            seen = set()
            if not was_checkpoint:
                tally["full_predecessor_bytes_copied"] += live_bytes
                tally["full_predecessor_entries_copied"] += len(previous)
                tally["peak_predecessor_bytes"] = max(live_bytes, tally["peak_predecessor_bytes"])
            for _ in range(count):
                tag, key_size, value_size = mutation_header.unpack_from(body, at)
                assert 0 < key_size <= 256 and tag in (0, 1, 2)
                start = at + mutation_header.size
                key = body[start:start + key_size]
                assert key not in seen
                seen.add(key)
                start += key_size
                at = start + value_size
                assert at <= len(body)
                if tag == 0:
                    assert not value_size
                    removed = previous.pop(key, None)
                    if removed is not None:
                        live_bytes -= len(removed) + len(key)
                    rows.pop(key, None)
                    continue
                encoded = body[start:at]
                old = previous.get(key)
                if tag == 2:
                    assert expected_splices and old is not None
                    base, left, right = splice_header.unpack_from(encoded)
                    assert base == len(old) and left + right <= base
                    value = old[:left] + encoded[12:] + old[base-right:]
                    expected_splices -= 1
                else:
                    value = encoded
                live_bytes += len(value) + (len(key) if old is None else -len(old))
                previous[key] = value
                if not was_checkpoint:
                    frame["logical_mutation_keys_and_values_bytes"] += len(key) + len(value)
                if not key.startswith(prefix):
                    continue
                new_rows = receipt_rows(value)
                if not was_checkpoint:
                    frame["room_puts"] += 1
                    frame["encoded_room_value_bytes"] += value_size
                    frame["logical_room_value_bytes"] += len(value)
                    frame["receipt_wire_bytes"] += sum(map(len, new_rows))
                if not was_checkpoint and old is not None:
                    unchanged = sum(map(len, new_rows & rows[key]))
                    left = equal_prefix(old, value)
                    right = equal_prefix(old[left:][::-1], value[left:][::-1])
                    savings = left + right - splice_header.size
                    frame["unchanged_receipt_wire_bytes"] += unchanged
                    if savings >= 256:
                        frame["candidate_single_splice_savings_bytes"] += savings
                        frame["candidate_single_splices"] += 1
                rows[key] = new_rows
            assert at == len(body) and not expected_splices
            if not was_checkpoint:
                tally.update(frame)
                tally["retained_noncheckpoint_frame_bytes"] += len(header) + len(body)
                tally["retained_noncheckpoint_frames"] += 1
    assert not frames and path.stat().st_size == offset
    return {"comparison": str(report_path), "comparison_sha256": hashlib.sha256(report_raw).hexdigest(),
            "source_commit": report["source_commit"], "wal_file": str(path), "wal_sha256": digest.hexdigest(),
            "checkpoint_revision": checkpoint, "last_revision": last,
            "counts": dict(tally)}


support = Path(__file__).resolve().parent
studies = [measure(Path(name)) for name in sys.argv[1:]]
dest = support / "day35-retained-wal-snapshot-copy-cost.json"
dest.write_text(json.dumps({
    "scope": "Closed fixture, latest retained post-checkpoint frames. Exact replay CRC, revision, predecessor and receipt-row checks. Full predecessor counts are an exact byte and entry lower bound for the detached std::map copy before applying each retained revision. Node, allocator and scratch overhead are excluded.",
    "study": studies,
}, indent=2) + chr(10))
print(str(dest), hashlib.sha256(dest.read_bytes()).hexdigest())
for study in studies:
    print(study["source_commit"], study["counts"])

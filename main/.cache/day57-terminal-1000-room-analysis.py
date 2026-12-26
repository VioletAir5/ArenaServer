"""Summarize retained key/value lengths in the stopped Day57 WAL."""
from collections import defaultdict
import json
from pathlib import Path
import struct
import zlib

root = Path("/home/wzt/ArenaServer/.cache")
wal = root / "v09-soak/v09-1imcrdp3/run/state/lobby/authority.wal"
target = root / "day57-terminal-1000-room-wal-value-lengths.json"
keys = {}
room_records = {}
samples = []

def group(key):
    if key.startswith(b"room-directory/archive/"):
        return "archive_head"
    if key.startswith(b"room-directory/replay/"):
        return "room_replay"
    if key.startswith(b"room-directory/"):
        return "room_directory"
    if key == b"authority/meta":
        return "authority_meta"
    if key == b"authority/core":
        return "authority_core"
    return "other"

def subtotal(revision):
    totals = defaultdict(lambda: {"keys": 0, "value_bytes": 0, "key_bytes": 0})
    for key, size in keys.items():
        count = totals[group(key)]
        count["keys"] += 1
        count["value_bytes"] += size
        count["key_bytes"] += len(key)
    samples.append({"revision": revision, "groups": dict(totals)})

with wal.open("rb") as file:
    basic = file.read(16)
    if basic.startswith(b"ARLOBBY1"):
        assert zlib.crc32(basic[:-4]) == int.from_bytes(basic[-4:], "big")
        revision, checkpoint = 0, 0
    else:
        hdr = basic + file.read(12)
        assert hdr.startswith(b"ARLOBBY2") and zlib.crc32(hdr[:-4]) == int.from_bytes(hdr[-4:], "big")
        revision, checkpoint = struct.unpack_from(">QI", hdr, 12)
    while header := file.read(24):
        tag, size, rev, payload_crc, header_crc = struct.unpack(">4sIQII", header)
        assert tag in {b"KVTX", b"KVSP", b"KVDS", b"KVMS"} and zlib.crc32(header[:20]) == header_crc
        payload = file.read(size)
        assert len(payload) == size and zlib.crc32(payload) == payload_crc
        assert rev == revision + (checkpoint == 0)
        count, = struct.unpack_from(">I", payload)
        pos = 4
        for _ in range(count):
            op, key_length, value_length = struct.unpack_from(">BII", payload, pos)
            pos += 9
            key = payload[pos:pos + key_length]
            pos += key_length
            if op == 0:
                assert value_length == 0
                keys.pop(key, None)
                room_records.pop(key, None)
            elif op == 1:
                keys[key] = value_length
                if group(key) == "room_directory" and key != b"room-directory/meta":
                    room_records[key] = payload[pos:pos + value_length]
            elif op == 2:
                before, prefix, suffix = struct.unpack_from(">III", payload, pos)
                assert keys[key] == before and prefix + suffix <= before and value_length >= 12
                keys[key] = prefix + suffix + value_length - 12
                if key in room_records:
                    old = room_records[key]
                    room_records[key] = old[:prefix] + payload[pos+12:pos+value_length] + (
                        old[before-suffix:] if suffix else b"")
                    assert len(room_records[key]) == keys[key]
            else:
                raise ValueError("unknown op")
            pos += value_length
        assert pos == len(payload) - (4 if tag == b"KVMS" else 0)
        if not checkpoint and rev in (20_000, 85_000, 125_000, 170_000, 205_000):
            subtotal(rev)
        revision = rev
        checkpoint = max(0, checkpoint - 1)
    subtotal(revision)
target.write_text(json.dumps(samples, indent=2) + "\n")
print(json.dumps(samples))

def varint(record, index):
    value, shift = 0, 0
    while True:
        byte = record[index]
        value |= (byte & 127) << shift
        index += 1
        if not byte & 128:
            return value, index
        shift += 7

by_lifecycle = defaultdict(lambda: defaultdict(int))
for record in room_records.values():
    index = 0
    counts = defaultdict(int)
    lifecycle = 0
    while index < len(record):
        start = index
        field, index = varint(record, index)
        number, kind = field >> 3, field & 7
        if kind == 0:
            value, index = varint(record, index)
            if number == 14:
                lifecycle = value
        elif kind == 2:
            width, index = varint(record, index)
            index += width
        else:
            raise ValueError("unexpected DirectoryRoom field")
        counts[number] += index - start
    assert index == len(record)
    group = by_lifecycle[lifecycle]
    group["rooms"] += 1
    group["total_encoded"] += len(record)
    group["worker_images"] += counts[6]
    group["inboxes"] += counts[10]
    group["operation_receipts"] += counts[11]
p = root / "day57-terminal-1000-room-room-fields.json"
p.write_text(json.dumps(by_lifecycle, indent=2) + "\\n")
print(json.dumps(by_lifecycle))


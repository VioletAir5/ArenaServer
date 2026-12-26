"""Summarize retained key/value lengths in the stopped Day57 WAL."""
from collections import defaultdict
import json
from pathlib import Path
import struct
import zlib

root = Path("/home/wzt/ArenaServer/.cache")
wal = root / "v09-soak/v09-qn3fea4x/run/state/lobby/authority.wal"
target = root / "day57-wal-value-lengths.json"
keys = {}
samples = []

def group(key):
    if key.startswith(b"room-directory/archive/"):
        return "archive_head"
    if key.startswith(b"room-directory/replay/"):
        return "room_replay"
    if key.startswith(b"room-directory/"):
        return "room_directory"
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
            elif op == 1:
                keys[key] = value_length
            elif op == 2:
                before, prefix, suffix = struct.unpack_from(">III", payload, pos)
                assert keys[key] == before and prefix + suffix <= before and value_length >= 12
                keys[key] = prefix + suffix + value_length - 12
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

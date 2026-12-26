from collections import defaultdict
from ctypes import CDLL, c_char_p, c_int, c_size_t, c_void_p, create_string_buffer, string_at
from pathlib import Path
from time import perf_counter_ns
import hashlib
import json
import struct

support = Path(__file__).resolve().parent
limit = 4 * 1024 * 1024

def pin(path):
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

def signature(lib, name, result, *arguments):
    func = getattr(lib, name)
    func.restype = result
    func.argtypes = arguments
    return func

lz4 = CDLL("liblz4.so.1")
lz4_bound = signature(lz4, "LZ4_compressBound", c_int, c_int)(limit)
lz4_encode = signature(lz4, "LZ4_compress_default", c_int, c_char_p, c_void_p, c_int, c_int)
lz4_decode = signature(lz4, "LZ4_decompress_safe", c_int, c_void_p, c_void_p, c_int, c_int)
zstd = CDLL("libzstd.so.1")
zstd_bound = signature(zstd, "ZSTD_compressBound", c_size_t, c_size_t)(limit)
zstd_encode = signature(zstd, "ZSTD_compress", c_size_t, c_void_p, c_size_t, c_char_p, c_size_t, c_int)
zstd_error = signature(zstd, "ZSTD_isError", c_int, c_size_t)
zstd_decode = signature(zstd, "ZSTD_decompress", c_size_t, c_void_p, c_size_t, c_void_p, c_size_t)

dest = create_string_buffer(max(lz4_bound, zstd_bound))
decoded = create_string_buffer(limit)
bookkeeping = 8  # Model a variant tag and original length. No format change here.

def try_compress(payload, algorithm):
    size = len(payload)
    start = perf_counter_ns()
    if algorithm == "lz4_default":
        out = lz4_encode(payload, dest, size, len(dest))
        assert out > 0
    else:
        out = zstd_encode(dest, len(dest), payload, size, 1)
        assert not zstd_error(out)
    encode_ns = perf_counter_ns() - start
    start = perf_counter_ns()
    if algorithm == "lz4_default":
        recovered = lz4_decode(dest, decoded, out, size)
    else:
        recovered = zstd_decode(decoded, size, dest, out)
        assert not zstd_error(recovered)
    decode_ns = perf_counter_ns() - start
    assert recovered == size and string_at(decoded, size) == payload
    return min(size, out + bookkeeping), encode_ns, decode_ns

def collect(comparison):
    proof = json.loads(comparison.read_bytes())["candidate"]["evidence"]
    evidence_path = Path(proof["path"])
    assert pin(evidence_path) == proof
    evidence = json.loads(evidence_path.read_bytes())
    assert evidence["controller_reaped"] and evidence["public_result"]["phases"][-1] == "tail-complete"
    wal_path = Path(evidence["root"]) / "state/lobby/authority.wal"
    hashes = hashlib.sha256()
    totals = defaultdict(lambda: {"frames":0, "uncompressed_bytes":0, "retained_bytes":0, "peak_payload_bytes":0,
                                 "encode_ns":0, "decode_ns":0, "largest_encode_ns":0, "largest_decode_ns":0})
    with wal_path.open("rb") as wal:
        opening = wal.read(28)
        assert opening[:8] == b"ARLOBBY2" and len(opening) == 28
        hashes.update(opening)
        checkpoints = struct.unpack_from(">I", opening, 20)[0]
        expected = struct.unpack_from(">Q", opening, 12)[0]
        while header := wal.read(24):
            assert len(header) == 24 and header[:4] in (b"KVTX", b"KVSP", b"KVDS", b"KVMS")
            size, revision = struct.unpack_from(">IQ", header, 4)
            assert 0 < size <= limit
            if checkpoints:
                assert revision == expected
                kind = "checkpoint"
                checkpoints -= 1
            else:
                expected += 1
                assert revision == expected
                kind = header[:4].decode()
            payload = wal.read(size)
            assert len(payload) == size
            hashes.update(header)
            hashes.update(payload)
            for name in ("lz4_default", "zstd_level1"):
                kept, encode, decode = try_compress(payload, name)
                row = totals[(name,kind)]
                row["frames"] += 1
                row["uncompressed_bytes"] += size + len(header)
                row["retained_bytes"] += kept + len(header)
                row["peak_payload_bytes"] = max(row["peak_payload_bytes"], size)
                row["encode_ns"] += encode
                row["decode_ns"] += decode
                row["largest_encode_ns"] = max(row["largest_encode_ns"], encode)
                row["largest_decode_ns"] = max(row["largest_decode_ns"], decode)
    totals = [{"codec": codec, "frame": kind, "retained_fraction": row["retained_bytes"]/row["uncompressed_bytes"], **row}
              for (codec,kind),row in sorted(totals.items())]
    return {"source_commit":evidence["source_commit"], "comparison":pin(comparison), "last_revision":expected,
            "wal":{"path":str(wal_path), "sha256":hashes.hexdigest(), "bytes":wal_path.stat().st_size},
            "totals_by_frame_kind":totals}

cases = []
for name in ("checkpoint-ownership", "wal-command-capacity"):
    comparison = support / ("day35-" + name + "-comparison.json")
    case = json.loads(comparison.read_bytes())["candidate"]
    if case["phase"] == "tail-complete":
        cases.append(collect(comparison))
assert cases
report = {"scope":"Offline byte-identical round trips of stored tail WAL frames from complete normal mixed-load runs. The current file starts at the final checkpoint, so its record mix is tail only. Report has aggregate byte counts, no payloads. Encode/decode readings are one local sample; they do not predict WAL fsync latency.",
          "hypothetical_frame_overhead_bytes":bookkeeping, "max_decoded_frame_bytes":limit,
          "max_extra_buffers_bytes":len(dest)+len(decoded), "cases":cases}
out=support/"day35-wal-tail-compressibility.json"
out.write_text(json.dumps(report,indent=2)+chr(10))
print(pin(out))
for case in cases:
    print(case["source_commit"][:8],case["wal"]["bytes"])
    for row in case["totals_by_frame_kind"]:
        print(row["codec"],row["frame"],row["frames"],row["uncompressed_bytes"],
              round(100*row["retained_fraction"],2),round(row["encode_ns"]/1e6,1),round(row["largest_encode_ns"]/1e6,2))

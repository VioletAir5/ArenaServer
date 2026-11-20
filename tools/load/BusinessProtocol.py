"""Bounded public TCP protocol used by the ordinary two-player load client.

The bytes match PacketCodec and JourneyProtocol; no test modules or private
service RPCs are imported. Response payloads and credentials stay in memory.
"""
from dataclasses import dataclass
import socket
import struct
import time

MAGIC = 0x4152454E
MAX_FRAME = 65536


class ProtocolError(ValueError):
    """A fixed protocol classification with no received bytes attached."""


def require(condition):
    if not condition:
        raise ProtocolError("public_protocol")


def varint(value):
    require(isinstance(value, int) and 0 <= value < 2**64)
    out = bytearray()
    while value >= 128:
        out.append((value & 127) | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def number(tag, value):
    return varint(tag << 3) + varint(value)


def blob(tag, value):
    return varint((tag << 3) | 2) + varint(len(value)) + value


def sint(tag, value):
    require(-(2**31) <= value < 2**31)
    return number(tag, (value << 1) ^ (value >> 31))


def fields(data):
    require(len(data) <= MAX_FRAME)
    out, offset, count = {}, 0, 0

    def take():
        nonlocal offset
        value = 0
        for shift in range(0, 70, 7):
            require(offset < len(data))
            byte = data[offset]
            offset += 1
            require(shift != 63 or byte <= 1)
            value |= (byte & 127) << shift
            if byte < 128:
                return value
        raise ProtocolError("public_protocol")

    while offset < len(data):
        count += 1
        require(count <= 4096)
        key = take()
        tag, kind = key >> 3, key & 7
        require(0 < tag < 2**29)
        if kind == 0:
            value = take()
        elif kind in (1, 5):
            size = 8 if kind == 1 else 4
            require(offset + size <= len(data))
            value = int.from_bytes(data[offset:offset + size], "little")
            offset += size
        elif kind == 2:
            size = take()
            require(size <= len(data) - offset)
            value = data[offset:offset + size]
            offset += size
        else:
            raise ProtocolError("public_protocol")
        out.setdefault(tag, []).append(value)
    return out


def scalar(values, key, default=0):
    rows = values.get(key, [default])
    require(len(rows) == 1)
    return rows[0]


def snapshot(raw):
    values, players = fields(raw), {}
    previous = 0
    for raw_player in values.get(5, []):
        row = fields(raw_player)
        player = scalar(row, 1)
        require(isinstance(player, int) and player > previous)
        previous = player
        signed = lambda n: (n >> 1) ^ -(n & 1)
        players[player] = dict(player=player, session=scalar(row, 2),
            epoch=scalar(row, 3), x=signed(scalar(row, 4)),
            y=signed(scalar(row, 5)), seq=scalar(row, 6),
            dx=signed(scalar(row, 7)), dy=signed(scalar(row, 8)))
    result = dict(room=scalar(values, 1), incarnation=scalar(values, 2),
        tick=scalar(values, 3), checksum=scalar(values, 4),
        version=scalar(values, 6), limit=(lambda n: (n >> 1) ^ -(n & 1))(
            scalar(values, 7)), players=players)
    require(result["version"] == 1 and result["incarnation"] > 0)
    pieces = [(1, 8), (result["room"], 8), (result["incarnation"], 8),
              (result["tick"], 8), (result["limit"], 4), (len(players), 8)]
    for row in players.values():
        pieces.extend((row[key], size) for key, size in (
            ("player", 8), ("session", 8), ("epoch", 8), ("x", 4),
            ("y", 4), ("seq", 8), ("dx", 4), ("dy", 4)))
    checksum = 14695981039346656037
    for value, size in pieces:
        for byte in (value & ((1 << (8 * size)) - 1)).to_bytes(size, "little"):
            checksum = ((checksum ^ byte) * 1099511628211) & (2**64 - 1)
    require(result["checksum"] == checksum)
    return result


def settlement(raw):
    row = fields(raw)
    return dict(result=scalar(row, 1), match=scalar(row, 2),
                room=scalar(row, 3), tick=scalar(row, 4),
                checksum=scalar(row, 5), reason=scalar(row, 6),
                winner=scalar(row, 7), players=tuple(row.get(8, [])))


def managed(raw):
    row = fields(scalar(fields(raw), 1))
    members = {}
    for raw_member in row.get(4, []):
        member = fields(raw_member)
        player = scalar(member, 1)
        require(player not in members)
        members[player] = dict(session=scalar(member, 2), epoch=scalar(member, 3),
                               ready=bool(scalar(member, 4)), presence=scalar(member, 5))
    result = dict(snapshot=snapshot(scalar(row, 1)), match=scalar(row, 2),
                  phase=scalar(row, 3), members=members,
                  played=scalar(row, 7), duration=scalar(row, 8))
    if 9 in row:
        result["settlement"] = settlement(scalar(row, 9))
    return result


@dataclass
class WireResult:
    request_id: int
    send_started_ns: int | None
    request_started_ns: int = 0
    write_completed_ns: int | None = None
    reply_received_ns: int | None = None
    terminal_ns: int | None = None
    outcome: str = "ok"
    code: int = 0
    body: bytes = b""

    def observation(self):
        # An explicit whitelist prevents response/token leakage into artifacts.
        row = {key: getattr(self, key) for key in (
            "request_id", "request_started_ns", "send_started_ns", "write_completed_ns",
            "reply_received_ns", "terminal_ns", "outcome", "code")}
        row["outcome_uncertain"] = (None if self.outcome == "business_error" else
            self.send_started_ns is not None and self.outcome in (
                "transport_timeout", "transport_error", "invalid_reply", "invalid_business_reply"))
        return row


class Peer:
    """One outstanding public request per socket, with one absolute 1s budget."""
    def __init__(self, port, deadline_ns, now_ns=time.monotonic_ns):
        self.now_ns, self.request_id, self.closed = now_ns, 0, False
        remaining = min(1.0, (deadline_ns - now_ns()) / 1_000_000_000)
        require(remaining > 0)
        self.socket = socket.create_connection(("127.0.0.1", port), remaining)
        try:
            self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            self.close()
            raise

    def exchange(self, message, payload, expected, deadline_ns):
        self.request_id += 1
        started = self.now_ns()
        result = WireResult(self.request_id, None, request_started_ns=started)
        deadline = min(deadline_ns, started + 1_000_000_000)
        try:
            require(not self.closed and self.request_id < 2**64)
            outgoing = number(1, self.request_id) + number(4, message) + blob(message, payload)
            require(len(outgoing) + 7 <= MAX_FRAME)
            packet = struct.pack("!IIHIB", MAGIC, len(outgoing) + 7, 1, 7, 1) + outgoing

            def remaining():
                value = (deadline - self.now_ns()) / 1_000_000_000
                if value <= 0:
                    raise TimeoutError()
                self.socket.settimeout(value)

            def exact(size):
                data = bytearray()
                while len(data) < size:
                    remaining()
                    piece = self.socket.recv(size - len(data))
                    if not piece:
                        raise EOFError()
                    data.extend(piece)
                return bytes(data)

            remaining()
            result.send_started_ns = self.now_ns()
            self.socket.sendall(packet)
            result.write_completed_ns = self.now_ns()
            prefix = exact(15)
            magic, length, kind, wire_id, version = struct.unpack("!IIHIB", prefix)
            require((magic, kind, wire_id, version) == (MAGIC, 2, 7, 1)
                    and 7 <= length <= MAX_FRAME)
            raw = exact(length - 7)
            result.reply_received_ns = self.now_ns()
            if result.reply_received_ns > deadline:
                raise TimeoutError()
            reply = fields(raw)
            require(scalar(reply, 1) == self.request_id)
            reply_kind = scalar(reply, 4)
            if reply_kind == 14:
                result.outcome = "business_error"
                result.code = scalar(fields(scalar(reply, 14)), 1)
                require(0 < result.code < 2**32)
            else:
                require(reply_kind == expected)
                result.body = scalar(reply, expected)
                require(isinstance(result.body, bytes))
        except (TimeoutError, socket.timeout):
            result.outcome = "transport_timeout"
        except (OSError, EOFError):
            result.outcome = "transport_error"
        except ProtocolError:
            result.outcome = "invalid_reply"
        finally:
            result.terminal_ns = self.now_ns()
        if result.outcome in ("transport_timeout", "transport_error", "invalid_reply"):
            self.close()
        return result

    def close(self):
        if not self.closed:
            self.closed = True
            self.socket.close()

    def orderly_close(self, deadline_ns):
        if self.closed:
            return False
        try:
            self.socket.shutdown(socket.SHUT_WR)
            while True:
                left = (deadline_ns - self.now_ns()) / 1_000_000_000
                if left <= 0:
                    raise TimeoutError()
                self.socket.settimeout(min(left, 1.0))
                if not self.socket.recv(1024):
                    return True
                raise ProtocolError("unexpected_after_detach")
        finally:
            self.close()
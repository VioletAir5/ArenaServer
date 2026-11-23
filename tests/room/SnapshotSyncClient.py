"""Apply acknowledged room snapshots over the public bot protocol."""
from dataclasses import dataclass
import struct

from RoomIntegrationTest import canonical_checksum, decode_fields, decode_player, snapshot, unsigned_field
from OnlinePresenceIntegrationTest import scalar
from WebSocketIntegrationTest import varint

MAX_SNAPSHOT_BYTES = 16 * 1024
MAX_SNAPSHOT_MEMBERS = 256


def message(tag, payload):
    return varint(tag << 3 | 2) + varint(len(payload)) + payload


@dataclass(frozen=True)
class SnapshotVersion:
    room: int
    incarnation: int
    route: int
    session_epoch: int
    membership: int
    tick: int
    checksum: int

    @classmethod
    def decode(cls, raw):
        fields = decode_fields(raw)
        return cls(*(scalar(fields, tag) for tag in range(1, 8)))

    def encode(self):
        numbers = (self.room, self.incarnation, self.route, self.session_epoch, self.membership, self.tick)
        fields = b"".join(unsigned_field(tag, n) for tag, n in enumerate(numbers, 1) if n)
        return fields + varint(7 << 3 | 1) + struct.pack("<Q", self.checksum)

    def received_state(self, state):
        return (self.room, self.incarnation, self.tick, self.checksum) == (
            state["room"], state["incarnation"], state["tick"], state["checksum"])


def removed_ids(fields):
    for chunk in fields:
        if isinstance(chunk, int):
            yield chunk
            continue
        value = shift = 0
        for b in chunk:
            assert shift < 64 and (shift < 63 or b <= 1), "invalid packed player ID"
            value |= (b & 127) << shift
            if b & 128:
                shift += 7
            else:
                yield value
                value = shift = 0
        assert shift == 0, "incomplete packed player ID"


def updated_state(base, delta, target):
    upserts = [decode_player(raw) for raw in delta.get(2, ())]
    removals = tuple(removed_ids(delta.get(3, ())))
    assert len(upserts) <= MAX_SNAPSHOT_MEMBERS and len(removals) <= MAX_SNAPSHOT_MEMBERS
    changed = [player["player"] for player in upserts]
    assert changed == sorted(set(changed)) and len(set(removals)) == len(removals)
    players = dict(base["players"])
    for player_id in removals:
        del players[player_id]
    for player in upserts:
        players[player["player"]] = player
    return dict(base, tick=target.tick, checksum=target.checksum, players=dict(sorted(players.items())))


def validate_state(state):
    assert 0 < state["limit"] <= 0x7fffffff and len(state["players"]) <= MAX_SNAPSHOT_MEMBERS
    for player in state["players"].values():
        assert player["player"] > 0 and player["session"] > 0 and player["epoch"] > 0
        assert abs(player["x"]) <= state["limit"] and abs(player["y"]) <= state["limit"]
        assert abs(player["dx"]) <= 1 and abs(player["dy"]) <= 1
        assert player["seq"] or not any(player[name] for name in ("x", "y", "dx", "dy"))
    assert state["checksum"] == canonical_checksum(state)


class SnapshotReplica:
    """Own a single client baseline fenced by current authenticated room state."""

    def __init__(self, room, incarnation, session_epoch, membership):
        self.binding = (room, incarnation, session_epoch, membership)
        self.state = self.version = None
        self.needs_full = False

    def payload(self):
        ack = b""
        if self.version is not None and not self.needs_full:
            ack = message(1, self.version.encode())
        return message(1, ack)

    def apply(self, raw):
        reply = decode_fields(raw)
        assert 1 not in reply and len(reply.get(2, ())) == 1, "expected one opted-in snapshot update"
        update = scalar(reply, 2)
        assert len(update) <= MAX_SNAPSHOT_BYTES, "snapshot update exceeds the client budget"
        fields = decode_fields(update)
        target = SnapshotVersion.decode(scalar(fields, 1))
        if (target.room, target.incarnation, target.session_epoch, target.membership) != self.binding:
            return "ignored"
        assert target.route > 0
        if self.version is not None:
            if (target.route, target.tick) < (self.version.route, self.version.tick):
                return "ignored"
            if target == self.version and not self.needs_full:
                return "ignored"

        try:
            assert (2 in fields) != (3 in fields), "incomplete snapshot update"
            if 2 in fields:
                candidate = snapshot(scalar(fields, 2))
            else:
                delta = decode_fields(scalar(fields, 3))
                baseline = SnapshotVersion.decode(scalar(delta, 1))
                if (self.needs_full or self.version != baseline
                        or target.route != baseline.route or target.tick <= baseline.tick):
                    self.needs_full = True
                    return "needs_full"
                candidate = updated_state(self.state, delta, target)
            assert target.received_state(candidate)
            validate_state(candidate)
        except (AssertionError, KeyError, TypeError):
            self.needs_full = True
            return "needs_full"

        self.state, self.version = candidate, target
        self.needs_full = False
        return "full" if 2 in fields else "delta"

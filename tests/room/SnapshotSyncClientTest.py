"""Public snapshot decoder regressions independent of a running stack."""
from dataclasses import replace
from pathlib import Path
import struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
for directory in ("tests/room", "tests/gateway/net"):
    sys.path.insert(0, str(ROOT / directory))

from RoomIntegrationTest import canonical_checksum, decode_fields, unsigned_field
from OnlinePresenceIntegrationTest import scalar
from SnapshotSyncClient import SnapshotReplica, SnapshotVersion, message
from WebSocketIntegrationTest import varint


def player_data(player):
    field_names = ("player", "session", "epoch", "x", "y", "seq", "dx", "dy")
    values = (player[k] << 1 ^ player[k] >> 31 if k in ("x", "y", "dx", "dy")
              else player[k] for k in field_names)
    return b"".join(unsigned_field(i, value) for i, value in enumerate(values, 1) if value)


def sample(tick, players):
    state = dict(room=31, incarnation=2, tick=tick, version=1, limit=100, players=players)
    return dict(state, checksum=canonical_checksum(state))


def header(state, session=6, route=3):
    return SnapshotVersion(31, 2, route, session, 9, state["tick"], state["checksum"])


def full(state, target):
    fields = b"".join(unsigned_field(i, state[k]) for i, k in enumerate(("room", "incarnation", "tick"), 1))
    fields += b"\x21" + struct.pack("<Q", state["checksum"])
    fields += b"".join(message(5, player_data(p)) for p in state["players"].values())
    fields += unsigned_field(6, 1) + unsigned_field(7, state["limit"] << 1)
    return message(2, message(1, target.encode()) + message(2, fields))


def patch(base, target, *, changed=(), removed=()):
    payload = message(1, base.encode())
    payload += b"".join(message(2, player_data(p)) for p in changed)
    if removed:
        payload += message(3, b"".join(varint(n) for n in removed))
    return message(2, message(1, target.encode()) + message(3, payload))


class SnapshotClientTest(unittest.TestCase):
    def setUp(self):
        self.client = SnapshotReplica(31, 2, 6, 9)
        self.player = dict(player=42, session=7, epoch=9, x=0, y=0, seq=0, dx=0, dy=0)
        self.other = dict(self.player, player=700, session=14)
        self.first = sample(10, {42: self.player, 700: self.other})
        self.baseline = header(self.first)

    def test_ack_follows_checksum_and_packed_roster_update(self):
        self.assertEqual(self.client.payload(), b"\x0a\x00")
        self.assertEqual(self.client.apply(full(self.first, self.baseline)), "full")
        ack = scalar(decode_fields(scalar(decode_fields(self.client.payload()), 1)), 1)
        self.assertEqual(SnapshotVersion.decode(ack), self.baseline)
        changed = dict(self.player, x=-1, dx=-1, seq=1)
        latest = sample(11, {42: changed})
        target = header(latest)
        self.assertEqual(self.client.apply(patch(self.baseline, target, changed=[changed], removed=[700])), "delta")
        self.assertEqual(self.client.state, latest)
        self.assertEqual(self.client.apply(full(self.first, self.baseline)), "ignored")
        self.assertEqual(self.client.state, latest)

    def test_missing_baseline_clears_ack_and_keeps_visible_state(self):
        self.assertEqual(self.client.apply(full(self.first, self.baseline)), "full")
        latest = sample(12, self.first["players"])
        target = header(latest)
        self.assertEqual(self.client.apply(patch(replace(self.baseline, tick=11), target)), "needs_full")
        self.assertEqual(self.client.payload(), b"\x0a\x00")
        self.assertEqual(self.client.state, self.first)
        self.assertEqual(self.client.apply(full(latest, target)), "full")
        self.assertEqual(self.client.state, latest)

    def test_reconnect_and_older_route_are_fenced(self):
        replacement = SnapshotReplica(31, 2, 8, 9)
        self.assertEqual(replacement.apply(full(self.first, self.baseline)), "ignored")
        self.assertIsNone(replacement.state)
        self.assertEqual(replacement.apply(full(self.first, header(self.first, session=8, route=5))), "full")
        advanced = sample(13, self.first["players"])
        self.assertEqual(replacement.apply(full(advanced, header(advanced, session=8, route=4))), "ignored")
        self.assertEqual(replacement.state, self.first)

    def test_bad_checksum_retains_last_applied_version(self):
        self.assertEqual(self.client.apply(full(self.first, self.baseline)), "full")
        newer = sample(14, self.first["players"])
        invalid = replace(header(newer), checksum=newer["checksum"] ^ 1)
        self.assertEqual(self.client.apply(full(newer, invalid)), "needs_full")
        self.assertEqual(self.client.version, self.baseline)
        self.assertEqual(self.client.payload(), b"\x0a\x00")


if __name__ == "__main__":
    unittest.main(verbosity=2)

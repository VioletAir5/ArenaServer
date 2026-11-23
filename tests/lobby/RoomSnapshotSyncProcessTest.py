#!/usr/bin/env python3
"""Verify opted-in snapshots and ordinary reconnect over a real six-process stack."""
import argparse
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

from LobbyProcessIntegrationTest import Acceptance as Journey, ROOT
from SnapshotSyncClient import SnapshotReplica
from StorageMigrationTest import require


class Acceptance(Journey):
    def replica(self, bot, grant):
        snapshot = bot.status()["snapshot"]
        player = snapshot["players"][grant["player"]]
        require(snapshot["room"] == self.room and player["session"] == grant["session"],
                "snapshot has a different authenticated binding")
        return SnapshotReplica(self.room, snapshot["incarnation"], grant["epoch"], player["epoch"])

    def next_delta(self, bot, replica):
        first = replica.version.tick
        last = None

        def advanced():
            nonlocal last
            kind, size = bot.sync_snapshot(replica)
            if kind == "delta" and replica.version.tick > first:
                last = size
                return True
            require(kind != "needs_full", "normal ACK did not produce an applicable snapshot")
            return False

        self.until(advanced, "a delta after the ACK", 4)
        return last

    def run(self):
        self.report["scope"] = "public TCP and WebSocket snapshot sync with normal connection close and JWT resume"
        self.setup()
        self.unchanged_journey()

        client = self.replica(self.alice, self.alice_grant)
        initial, full_bytes = self.alice.sync_snapshot(client)
        require(initial == "full", "new sync stream did not start with a full snapshot")
        delta_bytes = self.next_delta(self.alice, client)
        require(delta_bytes < full_bytes, "steady two-player delta is not smaller")
        legacy = self.bob.room_snapshot()
        require(legacy["room"] == client.state["room"] and
                legacy["players"] == client.state["players"], "legacy peer saw a different room")

        obsolete_ack = client.payload()
        old = self.alice_grant
        self.alice.close()
        self.alice = self.connect(True)
        resumed = self.alice.login(token=old["token"])
        require(resumed["resumed"] and resumed["session"] == old["session"] and
                resumed["room"] == self.room and resumed["epoch"] > old["epoch"],
                "normal reconnect changed the logical session or room")
        next_client = self.replica(self.alice, resumed)
        kind, resync_bytes = self.alice.sync_snapshot(next_client, obsolete_ack)
        require(kind == "full", "old connection ACK survived the reconnect fence")
        require(next_client.state["incarnation"] == client.state["incarnation"] and
                next_client.state["players"] == client.state["players"] and
                next_client.state["tick"] >= client.state["tick"],
                "full resync lost or regressed committed controls")
        resumed_delta_bytes = self.next_delta(self.alice, next_client)
        self.report["cases"].append(dict(name="legacy_full_and_tcp_ws_snapshot_sync", passed=True,
            full_bytes=full_bytes, delta_bytes=delta_bytes, reconnect_full_bytes=resync_bytes,
            reconnect_delta_bytes=resumed_delta_bytes, checksum=str(next_client.state["checksum"]),
            tick=next_client.state["tick"]))
        self.report["passed"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("descriptor", "auth", "lobby", "gateway", "room", "pg-bin", "report"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--repository-root", type=Path, default=ROOT)
    parser.add_argument("--pg-share", type=Path)
    parser.add_argument("--pg-lib", type=Path)
    args = parser.parse_args()
    args.repository_root = args.repository_root.resolve()
    # The normal case uses graceful termination for every owned service.
    with patch.object(subprocess.Popen, "kill", subprocess.Popen.terminate):
        fixture = Acceptance(args)
        try:
            fixture.run()
        except (Exception, KeyboardInterrupt) as error:
            fixture.report.update(passed=False, error=type(error).__name__ + ": " + str(error))
        finally:
            fixture.close()
    clean = (fixture.report.get("cluster_cleaned") is True and
             len(fixture.report["shutdowns"]) == 6 and fixture.report["forced_kills"] == 0)
    fixture.report["passed"] &= clean
    data = json.dumps(fixture.report, indent=2)
    fixture.assert_no_secrets(data)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(data + "\n")
    print(json.dumps(dict(passed=fixture.report["passed"], cases=fixture.report["cases"],
                          error=fixture.report.get("error"))))
    return 0 if fixture.report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

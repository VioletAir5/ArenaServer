from pathlib import Path
import hashlib
import json
import subprocess
import xml.etree.ElementTree as ET

out = Path(__file__).resolve().parent
source = out.parents[1]
build = source / ".cache/native-release"

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def git(*args):
    return subprocess.check_output(["git", *args], cwd=source, text=True).strip()

cases = (
    ("tests/shared/rpc/arena_rpc_multiplex_tests", 8, (
        "MultiplexedRpc.AdmissionReturnsOfferWhileFinalResultKeepsItsLoan",
        "MultiplexedRpc.AuthenticatedCallsKeepTheirContextAndCompleteOutOfOrder",
        "MultiplexedChannel.ManyCallIdsShareOneAcceptedSocket",
        "MultiplexedChannel.LaterRepliesPassAHeldEarlierCall",
        "MultiplexedChannel.BatchedFramesPreserveFifoAcrossRingWrap",
        "MultiplexedChannel.BatchedWritesRetireEveryPhysicalLoanOutsideLock",
        "MultiplexedChannel.ConcurrentProducersPreserveEveryCallOnTwoIoWorkers",
        "MultiplexedChannel.CoalescedReceiveKeepsCancelOrderAndYieldsWithinSixteenFrames",
    )),
    ("tests/lobby/arena_lobby_service_tests", 6, (
        "LobbyServiceTest.PhasedRoomInputAdmissionPrecedesDurableReceiptAndRetainsJobCredit",
        "LobbyServiceTest.PhasedRoomInputResultCapacityRejectsAtRealAuthorityBoundary",
        "LobbyServiceTest.ReservedRoomInputJobsDoNotBorrowOrdinaryPhysicalCapacity",
        "LobbyServiceTest.RoomInputRepliesWakeOnDurablePublicationBeforeServicePoll",
        "LobbyServiceTest.MultiplexedRoomInputsReplyFromDurableReceipts",
        "LobbyServiceTest.RoomInputServiceOverloadCountsOnlyTheJobLimit",
    )),
)

def verify_tests():
    logs = {}
    for rel, count, members in cases:
        executable = build / rel
        report = out / (executable.name + ".xml")
        log = out / (executable.name + "-final.log")
        with log.open("w") as stream:
            subprocess.run([executable, "--gtest_filter=" + ":".join(members),
                            "--gtest_output=xml:" + str(report)],
                           cwd=source, stdout=stream, stderr=subprocess.STDOUT, check=True)
        xml = ET.parse(report).getroot()
        assert xml.attrib["tests"] == str(count) and xml.attrib["failures"] == "0"
        logs[str(report)] = sha(report)
    log = out / "public-fixture-input-mux-final.log"
    with log.open("w") as stream:
        subprocess.run(["python3", "tests/lobby/PublicProcessFixtureTest.py", "-k", "input_mux"],
                       cwd=source, stdout=stream, stderr=subprocess.STDOUT, check=True)
    assert "Ran 9 tests" in log.read_text()
    logs[str(log)] = sha(log)
    return logs

paths = (
    "shared/generated/rpc.desc",
    "services/auth/ArenaAuth", "services/lobby/ArenaLobby",
    "services/gateway/app/ArenaServer", "services/room/worker/ArenaRoom",
    "tests/lobby/arena_public_hot_producer",
    *(row[0] for row in cases),
)
assert not git("status", "--porcelain")
head = git("rev-parse", "HEAD")
evidence = {
    "status": "passed", "source_commit": head, "view": str(build),
    "ELFs": {path: sha(build / path) for path in paths},
    "positive_report_sha256": verify_tests(),
    "normal_test_total": 23,
}
assert head == git("rev-parse", "HEAD") and not git("status", "--porcelain")
report = out / "release-evidence.json"
report.write_text(json.dumps(evidence, indent=2) + chr(10))
pointer = out / "latest-release.json"
pointer.write_text(json.dumps({"evidence": str(report), "sha256": sha(report)}, indent=2) + chr(10))
print(json.dumps({"evidence": str(report), "sha256": sha(report), "normal_test_total": 23}))

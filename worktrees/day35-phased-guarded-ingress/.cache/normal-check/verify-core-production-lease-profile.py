from pathlib import Path
import hashlib
import json
import subprocess
import xml.etree.ElementTree as ET

out = Path(__file__).resolve().parent
source = out.parents[1]
out = out / "production-tests-f810294"
out.mkdir(exist_ok=True)
build = source / ".cache/native-production"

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


reports = verify_tests()
assert not git("status","--porcelain")
authority = build / "tests/lobby/arena_lobby_authority_tests"
xml = out / "arena_lobby_authority_tests.xml"
with (out / "authority-final.log").open("w") as stream:
    subprocess.run([authority, "--gtest_filter=" + ":".join(['IngressPrefixTest.*', 'IngressQosTest.PressureRejectsOnlyOwningMemberAndOtherRoomsReachRealApply', 'IngressQosTest.CancelledCompletionRetainsItsOwnPressureLoanUntilReturn', 'IngressQosTest.PolicyPreservesResumeAndSeparatesNewMembershipPhysicalLoans', 'IngressQosTest.PolicyRefundsOnlyAdmissionRollbackAndNeverCachesAuthorization']),
                    "--gtest_output=xml:" + str(xml)], cwd=source, stdout=stream,
                   stderr=subprocess.STDOUT, check=True)
res = ET.parse(xml).getroot()
assert res.attrib["tests"] == "7" and res.attrib["failures"] == "0", res.attrib
reports[str(xml)] = sha(xml)
record = out / "core-integrated-positive.json"
record.write_text(json.dumps({"source_commit": git("rev-parse","HEAD"),
    "normal_test_total": 30, "positive_report_sha256": reports}, indent=2) + chr(10))
print(record, sha(record))

from pathlib import Path
import subprocess as s
import xml.etree.ElementTree as ET

normal = Path(__file__).resolve().parent
repo = normal.parents[1]
build = repo / ".cache/native-production"
masks = {
    "arena_atomic_journal_tests": [
        "DetachedIndexesShareOnlyUnchangedImmutableEntries",
        "RoomNamespaceSplicesRecoverAnUnchangedLogicalBatch",
        "ConcurrentCompareAndSwapHasExactlyOneWinner",
        "UnchangedPutPreservesOriginalAdmissionBounds",
    ],
    "arena_lobby_replay_tests": [
        "RealJournalRestartAndExistingReplayFilePreserveEveryChecksumAndAttempt",
        "NumericOrderingPreservesTicksBeyondSingleDigitKeys",
        "DifferentIncarnationsProduceSeparateCompleteArchives",
        "RealRuntimeSegmentsRestartRetireAndExportEveryChecksum",
        "LegacyHistoryContinuesExactlyOnceIntoDirectoryHistory",
    ],
    "arena_room_worker_tests": [
        "RealRpcCreateExecuteAndForwardCacheHaveOneCanonicalImage",
        "StageIsDurableInactiveIdempotentAndRequiresExactTransferActivation",
        "RestartNeverAuthorizesOldInstanceAndNewEpochResumesCurrentImage",
        "HealthReportsRealCacheAndStopReleasesDescriptors",
        "RestartReleasesDeadInstanceImagesAndPreservesEpochFences",
        "StartupCleansMultipleBatchesBeforeReadiness",
        "SequentialRpcReuseRequiresExplicitWorkerOptInAndDrainsIdleOwners",
    ],
}
suites = [
    "arena_atomic_journal_tests", "arena_lobby_replay_tests",
    "arena_room_worker_tests", "arena_room_migration_tests",
    "arena_lobby_authority_tests", "arena_lobby_service_tests",
    "arena_lobby_room_coordinator_tests",
]
for name in suites:
    destination = normal / (name + "-heartbeat-batch.xml")
    log = destination.with_suffix(".log")
    binary = next(build.glob("tests/**/" + name))
    if name in masks:
        count = len(masks[name])
        mask = ":".join("*." + item for item in masks[name])
    else:
        baseline = ET.parse(normal / (name + "-receipt-storage.xml")).getroot()
        count = int(baseline.attrib["tests"])
        mask = ":".join(t.get("classname") + "." + t.get("name") for t in baseline.iter("testcase"))
    if name == "arena_room_migration_tests":
        mask += ":RoomMigrationTest.IntermediateWireLimitIsExactAndCannotBeRepairedByLaterPruning"
        count += 1
    if name == "arena_lobby_service_tests":
        mask += ":LobbyServiceTest.AdjacentHeartbeatsShareOneDurableRevisionAndKeepSeparateReplies:LobbyServiceTest.ClosedUnknownHeartbeatKeepsQueuedClockAndStillCommitsOneRevision:LobbyServiceTest.HeartbeatIndexUsesExactGatewayAndFrozenLeaseWithoutReordering:LobbyServiceTest.ClosedHeartbeatMatchesFullInterpreterAndWaitsForSuccessfulWal:LobbyServiceTest.HeartbeatAndDetachFenceOldPhysicalConnectionsAndKeepCurrentBinding"
        count += 5
    if name == "arena_lobby_room_coordinator_tests":
        mask += ":RoomCoordinator.ConcurrentPublicWakeAndStopSealBeforeAuthorityRelease"
        count += 1
        pressure_tests = (
            "FullExecuteMethodKeepsColdDataCutoffUntilActualRepliesDrain",
            "LegacyNativeN1FillsMidPassAndResumesWithoutRejectedChurn",
            "CachedNativeN1DefersFullDataAndReopensTheSameSourceView",
            "NativeFullColdActivateUsesDataAndDoesNotHidePruneOrProbes",
        )
        mask += "".join(":RoomCoordinator." + test for test in pressure_tests)
        count += len(pressure_tests)
    cmd = [str(binary), "--gtest_filter=" + mask, "--gtest_output=xml:" + str(destination)]
    with log.open("w") as stream:
        result = s.run(cmd, cwd=repo, stdout=stream, stderr=s.STDOUT, timeout=240)
    if result.returncode:
        print(log.read_text()[-6200:], flush=True)
        result.check_returncode()
    tree = ET.parse(destination).getroot().attrib
    assert int(tree["tests"]) == count and not int(tree["failures"])
    print(name, tree["tests"], tree["failures"], flush=True)

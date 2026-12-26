set -euo pipefail
out="$(cat .cache/normal/day42-active-hot-cutoff)"
old="$(cat .cache/normal/day42-active-runtime-seams)"
export PATH="/home/wzt/ArenaServer/.cache/storage-venv/bin:$PATH"
targets=(arena_lobby_room_coordinator_tests arena_lobby_service_tests arena_hot_offer_service_tests)
focus='^(RoomCoordinator\.(StableOwnerUsesOneActivationAcrossCanonicalTicks|RollbackOnTheSameWorkerRequiresANewEpochActivation|RestartedWorkerUuidRequiresANewDurableActivation|CachedWorkRefreshesAProbeWithoutAnExternalCommit|WarmReadyDispatchAdvancesOnceThenOrdinaryKeepsNextDataTurn|ProfiledJ1ColdActivationDefersExecuteWithoutBurningTheCutoff|NativeFullColdActivateUsesDataAndDoesNotHidePruneOrProbes|CachedNativeN1DefersFullDataAndReopensTheSameSourceView|FullExecuteMethodKeepsColdDataCutoffUntilActualRepliesDrain))$'
four='^(LobbyServiceTest\.NormalAckExactCohortRetainsRealAckTailsUntilPhysicalWalDrain|RoomCoordinator\.TwoFullB64SubmissionsShareOneAuthorityTransaction|HotOfferService\.(RealWalSelectorsSurvivePublicTimeoutAndExportOneDrainedAlias|FailedRealWalCannotBecomeAnAppliedOrSuccessfulHotOffer))$'
printf '%s\n' "$focus" > "$out/focus.regex"
printf '%s\n' "$four" > "$out/four.regex"
build() {
  cmake --build "$2" -j3 --target "${targets[@]}" > "$out/$1-build.log" 2>&1
  printf '%s\n' "$?" > "$out/$1-build.exit"
}
run() {
  local label="$1"
  local dir="$2"
  local name_regex="$3"
  local jobs="$4"
  ctest --test-dir "$dir" -N -R "$name_regex" > "$out/$label-selection.log"
  local code=0
  TSAN_OPTIONS=halt_on_error=1 ctest --test-dir "$dir" --timeout 90 --output-on-failure -j"$jobs" -R "$name_regex" > "$out/$label.log" 2>&1 || code="$?"
  printf '%s\n' "$code" > "$out/$label.exit"
  printf '%s %s\n' "$label" "$code"
}
build release .cache/release
build tsan-o1 "$old/tsan-o1"
run release-focused .cache/release "$focus" 2
run tsan-o1-focused "$old/tsan-o1" "$focus" 1
run release-original-four .cache/release "$four" 1
run tsan-o1-original-four "$old/tsan-o1" "$four" 1
run release-architecture .cache/release '^ArchitectureBoundary' 2

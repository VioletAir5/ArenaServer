#!/usr/bin/env bash
set -euo pipefail
cov="$1"
report="$2"
profiles="$report/profiles"
mkdir "$report"
mkdir -m 700 "$profiles" "$report/gcov"
export GCOV_PREFIX="$profiles"
export GCOV_PREFIX_STRIP=0
python3 -B tests/domain/RunDeterministicDomain.py --build-dir "$cov" --output-dir "$report/single-pass" --repetitions 1
"$cov/tests/lobby/arena_verified_session_tests" --gtest_color=no > "$report/registry-recovery.log"
unset GCOV_PREFIX GCOV_PREFIX_STRIP
for relative in \
    'services/match/CMakeFiles/arena_match.dir/src/MatchQueue.cpp' \
    'services/lobby/CMakeFiles/arena_lobby_core.dir/src/OnlineRegistry.cpp' \
    'services/room/CMakeFiles/arena_room_runtime.dir/src/RoomRuntime.cpp'; do
    note="$cov/$relative.gcno"
    profile="$profiles$cov/$relative.gcda"
    test -f "$note"
    test -f "$profile"
    cp "$note" "$profile" "$report/gcov"
    (
        cd "$report/gcov"
        /usr/bin/gcov-15 -j -b -c "$report/gcov/$(basename "$note")"
    ) >> "$report/gcov.log"
done
baseline="$(cat .cache/day40-lifecycle/active-evidence)"
python3 -B .cache/day40-models/summarize-model-coverage.py "$report/gcov" "$baseline/day40-domain-quality.json" "$report/model-coverage.json"

#!/usr/bin/env bash
# Run the local CI matrix and verify reproducibility before publishing a package.
set -euo pipefail

cd "$(git -C "$(dirname -- "$0")" rev-parse --show-toplevel)"
mode=${1:-all}
if (( $# > 1 )); then
    mode=invalid
fi

case "$mode" in
    all) presets=(gcc15 gcc15-asan gcc15-tsan gcc15-release) ;;
    gcc15|gcc15-asan|gcc15-tsan|gcc15-release) presets=("$mode") ;;
    --format-only) presets=() ;;
    --help)
        printf '%s\n' 'Usage: tools/ci/check.sh [all|gcc15|gcc15-asan|gcc15-tsan|gcc15-release|--format-only]'
        exit 0
        ;;
    *)
        printf '%s\n' 'Invalid mode. Run tools/ci/check.sh --help.' >&2
        exit 2
        ;;
esac

format_base=${ARENA_FORMAT_BASE:-HEAD^}
formatter=${ARENA_CLANG_FORMAT:-clang-format}
git diff --check "$format_base"
git clang-format --diff --binary "$formatter" --extensions c,h,cc,cpp,hpp \
    "$format_base" -- domain services shared tests
if [[ "$mode" == --format-only ]]; then
    exit 0
fi

export ASAN_OPTIONS=${ASAN_OPTIONS:-detect_leaks=1:halt_on_error=1}
export UBSAN_OPTIONS=${UBSAN_OPTIONS:-halt_on_error=1}
export TSAN_OPTIONS=${TSAN_OPTIONS:-halt_on_error=1}
export SOURCE_DATE_EPOCH
SOURCE_DATE_EPOCH=$(git show -s --format=%ct HEAD)
export LC_ALL=C TZ=UTC

for preset in "${presets[@]}"; do
    cmake --preset "$preset"
    cmake --build --preset "$preset"
    ctest --preset "$preset"
    if [[ "$preset" == gcc15-asan ]]; then
        timeout 75s build-asan/tests/shared/protocol/arena_packet_fuzz_smoke 60
    fi
done

if [[ "$mode" != all && "$mode" != gcc15-release ]]; then
    exit 0
fi

output="$PWD/.cache/ci"
mkdir -p -- "$output"
scratch=$(mktemp -d -- "$output/release-verify.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
first="$scratch/first"
second="$scratch/second"

# Compare the artifacts actually shipped, including the generated RPC descriptor.
cmake --install build-release --prefix "$first/build" --component Runtime --strip
cmake --preset gcc15-release -B "$scratch/rebuild" -DBUILD_TESTING=OFF
cmake --build "$scratch/rebuild" --parallel ${ARENA_RELEASE_REBUILD_JOBS:-4} \
    --target ArenaAuth ArenaLobby ArenaRoom ArenaServer
cmake --install "$scratch/rebuild" --prefix "$second/build" --component Runtime --strip
runtime_artifacts=(
    build/services/auth/ArenaAuth
    build/services/gateway/app/ArenaServer
    build/services/lobby/ArenaLobby
    build/services/room/worker/ArenaRoom
    build/shared/generated/rpc.desc
)
(cd "$first" && sha256sum "${runtime_artifacts[@]}") > "$first/sha256sums.txt"
(cd "$second" && sha256sum "${runtime_artifacts[@]}") > "$second/sha256sums.txt"
diff -u "$first/sha256sums.txt" "$second/sha256sums.txt"

install -d "$first/services/storage" "$first/shared/runtime" "$first/tools/runtime" "$first/deploy/nginx"
install -m 0644 services/storage/*.py services/storage/requirements.txt "$first/services/storage/"
install -m 0644 shared/runtime/*.py shared/runtime/requirements.txt "$first/shared/runtime/"
install -m 0644 tools/runtime/RunServices.py "$first/tools/runtime/"
install -m 0644 deploy/nginx/arena.conf "$first/deploy/nginx/"
install -d "$first/services/storage/migrations"
install -m 0644 services/storage/migrations/*.sql "$first/services/storage/migrations/"

archive="arena-linux-$(uname -m).tar.gz"
tar --sort=name --mtime="@$SOURCE_DATE_EPOCH" --owner=0 --group=0 --numeric-owner \
    -C "$first" -cf - . | gzip -n > "$scratch/$archive"
mv -f -- "$scratch/$archive" "$output/$archive"
printf 'Release hashes match. Package %s\n' "$output/$archive"

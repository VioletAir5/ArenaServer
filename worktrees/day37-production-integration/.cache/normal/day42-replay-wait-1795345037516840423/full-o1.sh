set -eu
out="$(cat .cache/normal/day42-active-replay-wait)"
previous="$(cat .cache/normal/day42-active-full-o1)"
build="$(cat .cache/normal/day42-active-runtime-seams)/tsan-o1"
test "$(git rev-parse HEAD)" = "$(cat "$out/source-commit")"
test -z "$(git status --porcelain)"
sha256sum --check "$out/candidate-source.sha256"
export PATH="/home/wzt/ArenaServer/.cache/storage-venv/bin:$PATH"
cmake --build "$build" -j4 > "$out/full-build.log" 2>&1
exclude="$(cat "$previous/exclude.regex")"
ctest --test-dir "$build" --show-only=json-v1 -E "$exclude" > "$out/full-catalog.json"
python3 -B - "$out" "$previous" <<'PY'
import json,sys
from pathlib import Path
out,prior=map(Path,sys.argv[1:])
def names(file):
    tested=[row["name"] for row in json.loads(file.read_bytes())["tests"]]
    assert len(tested)==len(set(tested))
    return set(tested)
before=names(prior/'o1-catalog.json')
after=names(out/'full-catalog.json')
value=dict(earlier=len(before),current=len(after),missing=sorted(before-after),added=sorted(after-before))
(out/'scope-parity.json').write_text(json.dumps(value,indent=2)+'\n')
assert value==dict(earlier=1635,current=1635,missing=[],added=[])
print(value,flush=True)
PY
code=0
TSAN_OPTIONS=halt_on_error=1 ctest --test-dir "$build" --output-on-failure --timeout 90 -j4 -E "$exclude" > "$out/full-o1.log" 2>&1 || code="$?"
printf '%s\n' "$code" > "$out/full-o1.exit"
rg -n 'WARNING: ThreadSanitizer|FATAL: ThreadSanitizer|tests failed out of|Total Test time|^[[:space:]]+[0-9]+ -' "$out/full-o1.log" | cut -c 1-260
exit "$code"

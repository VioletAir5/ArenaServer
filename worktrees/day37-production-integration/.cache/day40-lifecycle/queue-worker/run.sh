#!/bin/bash
set -eu
root="$PWD"
dir="$root/.cache/day40-lifecycle/queue-worker"
cov="$root/.cache/day40-lifecycle/coverage-build"
cd "$dir"
flags=(-std=c++23 -g -O0 -fprofile-abs-path --coverage -pthread -I"$root/services/match/include" -I"$root/shared/include" -I"$root/domain/include" -isystem "/home/wzt/ArenaServer/build/_deps/googletest-src/googletest/include")
/usr/bin/g++-15 "${flags[@]}" -c "$root/services/match/src/MatchQueue.cpp" -o MatchQueue.o
/usr/bin/g++-15 "${flags[@]}" "$root/tests/match/MatchQueueTest.cpp" "$root/tests/match/MatchQueueRecoveryTest.cpp" MatchQueue.o "$cov/shared/libarena_logging.a" "$root/.cache/release/lib/libgtest_main.a" "$root/.cache/release/lib/libgtest.a" -lcrypto -o test
./test > test.log || { tail -70 test.log; exit 1; }
gcov-15 -j -b -c MatchQueue.gcno > gcov.log
python3 - <<'PY'
import json,gzip,pathlib
a=next(x for x in json.load(gzip.open('MatchQueue.gcov.json.gz'))['files'] if x['file'].endswith('/MatchQueue.cpp'))
bb=[b for l in a['lines'] for b in l['branches']]
print('Branch',sum(b['count']>0 for b in bb),len(bb))
print('Lines',sum(l['count']>0 for l in a['lines']),len(a['lines']))
PY

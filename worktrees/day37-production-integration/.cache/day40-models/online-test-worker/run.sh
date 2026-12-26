set -eu
root="$PWD"
d="$root/.cache/day40-models/online-test-worker"
cov="$root/.cache/day40-models/coverage-build"
baseline="$root/.cache/day40-models/supplement-1795331235112679671/final-coverage/gcov/OnlineRegistry.cpp.gcov.json.gz"
python3 - "$cov" "$d" <<'PY'
from pathlib import Path
import json,shlex,subprocess,sys
cov,d=map(Path,sys.argv[1:])
cmds=json.loads((cov/'compile_commands.json').read_text())
item=next(x for x in cmds if x['file'].endswith('/tests/auth/OnlineRegistryTest.cpp') and '/arena_domain_policy_tests.dir/' in x['command'])
argv=shlex.split(item['command'])
argv[argv.index('-o')+1]=str(d/'case.o')
subprocess.run(argv,cwd=cov,check=True)
lines=subprocess.run(['ninja','-t','commands','arena_domain_policy_tests'],cwd=cov,check=True,text=True,capture_output=True).stdout.splitlines()
argv=shlex.split(next(x for x in lines if x.startswith(': && /usr/bin/g++-15 ') and ' -o tests/domain/arena_domain_policy_tests ' in x))[2:-2]
for i,value in enumerate(argv):
 if value.endswith('/OnlineRegistryTest.cpp.o'):argv[i]=str(d/'case.o')
argv[argv.index('-o')+1]=str(d/'test')
subprocess.run(argv,cwd=cov,check=True)
PY
cd "$d"
profiles=$(mktemp -d "$d/profiles-XXXXXX")
GCOV_PREFIX="$profiles" GCOV_PREFIX_STRIP=0 ./test --gtest_filter='OnlineRegistryPresenceTest.*' > test.log
rel=services/lobby/CMakeFiles/arena_lobby_core.dir/src/OnlineRegistry.cpp
data="$profiles$cov/$rel.gcda"
cp "$cov/$rel.gcno" "$(dirname "$data")"
gcov-15 -j -b -c "$data" > gcov.log
python3 - "$baseline" <<'PY'
import gzip,json,sys
def load(path):
  lines=next(x for x in json.load(gzip.open(path))['files'] if x['file'].endswith('/OnlineRegistry.cpp'))['lines']
  return {(l['line_number'],l.get('function_name'),i):b['count'] for l in lines for i,b in enumerate(l['branches'])}
base=load(sys.argv[1])
current=load('OnlineRegistry.cpp.gcov.json.gz')
assert base.keys()==current.keys()
added=[k for k,v in current.items() if v and not base[k]]
print('Baseline, added, total:',sum(bool(v) for v in base.values()),len(added),len(base))
print('Newly covered lines:',*[k[0] for k in sorted(added)])
PY
tail -4 test.log

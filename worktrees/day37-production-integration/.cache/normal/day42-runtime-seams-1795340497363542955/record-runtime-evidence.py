import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

root = Path.cwd()
out = Path(__file__).resolve().parent
ledger = Path('/home/wzt/ArenaServer/.cache/64day-progress.json')
old = ledger.read_bytes()
data = json.loads(old)
target = subprocess.check_output(['git','rev-parse','HEAD'], text=True).strip()
assert (out/'baseline-commit').read_text().strip() == target
assert not subprocess.check_output(['git','status','--porcelain'])
assert data['day42_native_architecture_contracts']['commit'] == target
def sha(data): return hashlib.sha256(data).hexdigest()
def report(name):
    file = out/name
    return dict(path=str(file), sha256=sha(file.read_bytes()))
def contents(name): return (out/name).read_text()
def no_race(log):
    return not re.search(r'(WARNING|FATAL): ThreadSanitizer', log)
def probe(name):
    log = contents(name)
    markers = re.findall(r'\[DEBUG-[^\]]+\] (.+?)(?=\\n|\n|$)', log)
    clauses = [dict((key, int(value)) for key,value in re.findall(r'(\w+)=(-?\d+)', line)) for line in markers]
    outcomes = re.findall(r'^\[\s+(PASSED|FAILED)\s+\] (\d+) test(?:s)?\.?$', log, re.M)
    passed = sum(int(count) for status,count in outcomes if status == 'PASSED')
    selected = len(re.findall(r'^\[ RUN      \] ', log, re.M))
    errors = re.findall(r'(?m)^.+?:(\d+): Failure\n((?:.*\n){1,4})',log)
    assert no_race(log)
    return dict(report=report(name), passed=passed, selected=selected,
                measurements=clauses, failure_assertions=[dict(line=int(line), witness=witness.strip()) for line,witness in errors],
                runtime_tsan_reports=0)

assert contents('release-existing.exit').split() == ['0','0','0']
assert contents('tsan-o1-build.exit').strip() == '0'
o1_log = contents('tsan-o1-focused.log')
assert no_race(o1_log)
o1 = dict(re.findall(r'^\s*\d+/4 Test\s+#\d+:\s+(\S+)\s+\.+[ \t]*(\*{3}\w+|Passed)', o1_log, re.M))
assert len(o1) == 4
assert list(o1.values()).count('Passed') == 2
pinned_run = 'independent existing Release build and fresh fully instrumented Debug with -O1 -g1'
record = dict(
    commit=target, branch='codex/day42-tsan-normal',
    scope='Private normal validation and temporary diagnostics; no tracked source, deadlines or assertions changed',
    release=dict(passed=4, existing_build=True, evidence=[report(name) for name in (
        'release-existing.sha256','release-existing-room.log','release-existing-normal.log','release-existing-hot.log')]),
    tsan_o1=dict(scope=pinned_run, runtime_tsan_reports=0, host_flags='-fsanitize=thread -fno-omit-frame-pointer -g -O1 -g1',
                 exit_code=int(contents('tsan-o1-focused.exit').strip()), results=o1,
                 selection=report('tsan-o1-selection.log'), report=report('tsan-o1-focused.log'),
                 build=report('tsan-o1-build.log'), configuration=report('tsan-o1/CMakeCache.txt')),
    debug_clock_comparison=dict(
        original_fixture=probe('probe-room-baseline.log'),
        actual_fixture_steady_clock=probe('probe-room-clock.log'),
        conclusion='The fake clock can expire a case during setup. Keeping steady time did not remove warmup and duplicate-RPC failures.'),
    service_observation=dict(
        normal_ack=probe('normal-probe.log'), hot_last=probe('hot-probe.log'),
        hot_first=probe('hot-first-probe.log'),
        scope='Diagnostic-only fixed cohort of 1001; no changes to application, deadlines, or locked-in fixture.'),
    graph=dict(status=data['day42_native_architecture_contracts']['graph']['status'],
               analyzed_source=target, baseline=data['day42_native_architecture_contracts']['graph']['baseline'],
               domain='uninitialized', scope='No new tracked source in this diagnostic turn')
)
assert record['debug_clock_comparison']['original_fixture']['selected'] == 3
assert record['debug_clock_comparison']['actual_fixture_steady_clock']['selected'] == 3
assert record['service_observation']['hot_first']['selected'] == 2
summary = out/'runtime-seams.json'
summary.write_text(json.dumps(record, ensure_ascii=False, indent=2)+'\n')
data['day42_runtime_seam_diagnosis'] = dict(record, evidence=report(summary.name))
data['next'] = ('Day42: explain how the existing cutoff and scheduling lanes reach a WAL-admitted hot input '
                'and why the first NORMAL ACK is variable; the true-rate test is separate and remains open. '
                'Keep the original normal scope, Day35 software admission, Day39 P99, Day40 registry coverage, and Day41.')
data['last_goal_turn_classification'] = (
    'progress: exact same failures passed Release; O1 TSan resolved two in one controlled comparison; '
    'clock and room-order interventions and final ACK gauges stored; original full TSan remains open.')
data['previous_ledger_sha256'] = sha(old)
now = time.time_ns()
assert now > data['updated_unix_ns']
data['updated_unix_ns'], data['updated_unix'] = now, now // 1_000_000_000
tmp = ledger.with_name(ledger.name+'.'+str(now)+'.tmp')
with tmp.open('x', encoding='utf-8') as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
    f.write('\n')
assert ledger.read_bytes() == old
os.replace(tmp, ledger)
print(summary)
for key,res in record['service_observation'].items():
    if isinstance(res,dict):
        print(key, res['passed'], res['selected'], res['measurements'])

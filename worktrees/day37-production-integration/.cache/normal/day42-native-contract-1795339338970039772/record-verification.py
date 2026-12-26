import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

root = Path.cwd()
normal = root / '.cache/normal'
out = Path(__file__).resolve().parent
ledger = Path('/home/wzt/ArenaServer/.cache/64day-progress.json')
prior = Path((normal/'day42-active-room-fixture-clock').read_text().strip())
target = (out/'source-commit').read_text().strip()
assert target == subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
assert not subprocess.check_output(['git', 'status', '--porcelain'])
def sha(data):
    return hashlib.sha256(data).hexdigest()
def ref(path):
    return {'path': str(path), 'sha256': sha(path.read_bytes())}
def load(path):
    return json.loads(path.read_bytes())
def results(path):
    data = path.read_text()
    scope = re.search(r'(\d+) tests failed out of (\d+)', data)
    assert scope
    failed_count, count = map(int, scope.groups())
    outcomes = dict(re.findall(r'^[ \t]*\d+/\d+[ \t]+Test[ \t]+#\d+:[ \t]+(.+?)[ \t]+\.+[ \t]*(\*{3}\S+|Passed)[ \t]+[0-9.]+ sec$', data, re.M))
    assert len(outcomes) == count
    failed = [name for name, status in outcomes.items() if status != 'Passed']
    assert len(failed) == failed_count
    warnings = len(re.findall(r'(?:WARNING|FATAL): ThreadSanitizer', data))
    return dict(selected=count, passed=count-failed_count, failed=failed,
                tsan_diagnostics=warnings, report=ref(path)), outcomes

def architecture(directory):
    lint, first, second = files = [directory / name for name in (
        'boundary-lint.json', 'boundary-contract-report.json', 'boundary-contract-shard2-report.json')]
    lint_report, first_report, second_report = map(load, files)
    assert all(report['passed'] for report in (lint_report, first_report, second_report))
    assert not lint_report['issues']
    shard_one, shard_two = (report['shard'] for report in (first_report, second_report))
    assert shard_one['full_order'] == shard_two['full_order']
    assert not (set(shard_one['executed']) & set(shard_two['executed']))
    assert set(shard_one['executed'] + shard_two['executed']) == set(shard_one['full_order'])
    contracts = first_report['baseline_contracts']
    assert contracts['qualified_declared'] == contracts['qualified_registered']
    assert first_report['baseline_contracts'] == second_report['baseline_contracts']
    return dict(ctest_tests=3, registered_rpcs=len(contracts['qualified_declared']),
                full_source_mutations=len(shard_one['full_order']),
                native_source_unit_cases=first_report['coverage']['native_registration_units'],
                diagnostics=0, reports=[ref(path) for path in files])

broad_file, isolated_file = (out / name for name in ('full-normal-tsan.log', 'isolated-tsan.log'))
broad, broad_outcomes = results(broad_file)
isolated, isolated_outcomes = results(isolated_file)
assert broad['selected'] == 1635
assert set(isolated_outcomes) == set(broad['failed'])
assert isolated['selected'] == 4
runtime = {name: status for name, status in broad_outcomes.items()
           if name.startswith(('ArchitectureBoundary', 'RoomWire.', 'OperationsServerTest.',
                               'HotOperationsServerTest.', 'HotOfferOperations.'))}
assert len(runtime) == 39 and set(runtime.values()) == {'Passed'}
broad['scope'] = ref(prior/'broad-scope.json')
broad['architecture_and_runtime_contract_tests_passed'] = len(runtime)
isolated['selection'] = ref(out/'isolated-tsan-selection.log')
graph_path = normal/'graph-preflight-day42-native.json'
graph = load(graph_path)
assert graph['sourceCommit'] == target and graph['baselinePreserved']
fresh = {path: graph['analyses'][path]['evidence']['status'] for path in graph['freshAnalysisFiles']}
assert set(fresh.values()) == {'succeeded'}
counts = {}
for result in graph['analyses'].values():
    status = 'deleted' if result.get('deleted') else result['evidence']['status']
    counts[status] = counts.get(status, 0) + 1
graph_evidence = dict(ref(graph_path), source=target, baseline=graph['baselineCommit'],
                      status=graph['status'], fresh=fresh, counts=counts, domain='uninitialized')
record = dict(commit=target, branch='codex/day42-tsan-normal',
              scope='Static architecture contracts and test fixtures only. Production service code unchanged.',
              release=architecture(out/'release'), tsan_architecture=architecture(out/'tsan'),
              release_ctest=ref(out/'architecture-release.log'), broad=broad, isolated=isolated,
              graph=graph_evidence)
(out/'verification.json').write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n')

old = ledger.read_bytes()
data = json.loads(old)
data['day42_native_architecture_contracts'] = record
data['graph_status'] = (f"{graph['status']} at {target}; recent architecture Python sources parsed; "
                        f"last valid {graph['baselineCommit']} preserved; domain uninitialized")
data['verification_scope_hardware']['decision'] = (
    'User reconfirmed that genuinely hardware-limited checks may be skipped. '
    'Scope remains evidence-based; previously measured misses remain in the record.')
data['verification_scope_hardware']['day38_durable_ack'] = (
    'Skip further repetitions of the 10 ms final durable ACK check on this WSL storage. '
    'Independent ordered fdatasync-pair P99 was 13.996574 ms; prior live SLO miss retained.')
data['verification_scope_hardware']['day42_tsan'] = (
    'No hardware-only attribution for current Lobby/Room assertions; parallel and serial outcomes retained.')
data['next'] = ('Continue the remaining Lobby/Room sanitizer assertion diagnosis using exact test names. '
                'Keep Day35 software admission, Day39 tracing p99, Day40 registry branch coverage, '
                'and Day41 long-run coverage open.')
data['last_goal_turn_classification'] = (
    'progress: local source contract commit; all three architecture groups pass in release and TSan, '
    f"normal TSan {broad['passed']}/{broad['selected']}, isolated failures recorded")
data['previous_ledger_sha256'] = sha(old)
now = time.time_ns()
assert now > data['updated_unix_ns']
data['updated_unix_ns'] = now
data['updated_unix'] = now // 1_000_000_000
tmp = ledger.with_name(ledger.name + '.' + str(now) + '.tmp')
with tmp.open('x', encoding='utf-8') as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
    f.write('\n')
assert ledger.read_bytes() == old
os.replace(tmp, ledger)
print(out/'verification.json')
print(json.dumps(dict(broad=broad, isolated=isolated, graph=graph_evidence), ensure_ascii=False))

import collections
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

out = Path(sys.argv[1])
ledger = Path('/home/wzt/ArenaServer/.cache/64day-progress.json')

def artifact(path):
    return {'path': str(path.resolve()), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}

def checked_artifact(ref):
    assert artifact(Path(ref['path'])) == ref, ref
    return json.loads(Path(ref['path']).read_text())

def ctest(path, exit_path, expected):
    log = path.read_text(errors='replace')
    failed_count, selected = map(int, re.search(r'(\d+) tests failed out of (\d+)', log).groups())
    assert selected == expected
    status = int(exit_path.read_text())
    assert (status == 0) == (failed_count == 0)
    outcomes = dict(re.findall(
        r'^[ \t]*\d+/\d+[ \t]+Test[ \t]+#\d+:[ \t]+(.+?)[ \t]+\.+[ \t]*(\*{3}\S+|Passed)[ \t]+[0-9.]+ sec$',
        log, re.M))
    assert len(outcomes) == selected, (len(outcomes), selected)
    failed = {name: result for name, result in outcomes.items() if result != 'Passed'}
    assert len(failed) == failed_count
    reports = re.findall(r'(?m)^(?:WARNING|FATAL): ThreadSanitizer.*$', log)
    elapsed = float(re.search(r'Total Test time \(real\) =\s+([0-9.]+) sec', log).group(1))
    return {'log': artifact(path), 'exit_code': status, 'selected': selected, 'passed': selected-failed_count,
            'failed': failed, 'runtime_tsan_reports': reports, 'elapsed_s': elapsed}, outcomes

def atomic_write(path, raw):
    temp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    with temp.open('xb') as handle:
        handle.write(raw)
    os.replace(temp, path)

def encode(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + '\n').encode()

commit = (out / 'source-commit').read_text().strip()
assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip() == commit
assert not subprocess.check_output(['git', 'status', '--porcelain'], text=True)
focused = {}
for mode in ('release', 'default', 'o1'):
    result, _ = ctest(out / f'{mode}-candidate-ctest.log', out / f'{mode}-candidate-ctest.exit', 24)
    assert result['passed'] == 24 and not result['runtime_tsan_reports']
    path = out / f'{mode}-exact-allocation.log'
    log = path.read_text()
    timer = log.count('[TEST-FAULT] exact timer heap-entry vector allocation failed once')
    deque = log.count('[TEST-FAULT] exact archive Job deque node allocation failed once')
    assert (timer, deque, log.count('[  PASSED  ] 2 tests.')) == (3, 9, 3)
    result['allocation_witness'] = {
        'report': artifact(path), 'timer_heap': timer, 'job_deque_node': deque, 'repetitions': 3}
    focused[mode] = result

scope_file = out / 'scope-parity.json'
scope = json.loads(scope_file.read_text())
assert scope == dict(earlier=1635, current=1635, missing=[], added=[])
whole, outcomes = ctest(out / 'full-o1.log', out / 'full-o1.exit', 1635)
catalog = json.loads((out / 'full-catalog.json').read_text())
assert set(outcomes) == {case['name'] for case in catalog['tests']}
cancel = [name for name, outcome in outcomes.items()
          if outcome == 'Passed' and re.search(r'(Drain.*Cancel|Cancel.*Drain|Stop.*Cancel|Cancel.*Stop)', name)]
assert cancel
graph_path = Path('.cache/normal/graph-preflight-day42-replay-wait.json')
graph = json.loads(graph_path.read_text())
assert graph['sourceCommit'] == commit and graph['baselinePreserved']
assert graph['preservedBefore'] == graph['preservedAfter']
fresh = {name: graph['analyses'][name]['evidence']['status'] for name in graph['freshAnalysisFiles']}
graph_statuses = collections.Counter('deleted' if record.get('deleted') else record['evidence']['status'] for record in graph['analyses'].values())
graph_summary = {'report': artifact(graph_path), 'source': commit, 'baseline': graph['baselineCommit'],
                 'status': graph['status'], 'preserved': True, 'fresh_files': fresh,
                 'status_counts': dict(graph_statuses), 'domain': 'uninitialized'}

original = ledger.read_bytes()
data = json.loads(original)
restart = data['day42_planned_business_restarts']
restart_raw = checked_artifact(restart['report'])
admission = data['day42_production_listener_cutover']
for ref in admission['case_reports']:
    checked_artifact(ref)
assert restart['qualified_planned_restarts'] == 100 and restart['actual_graceful_exit_max_ms'] <= 10000
assert restart['parent_fd_deltas'] == [0] * 20 and restart['stale_routes_rejected'] == 20
assert restart['zombie_room_member_bindings'] == 0 and restart['owned_forced_kills'] == 0
assert admission['cutover_peak_ms'] <= admission['limit_ms'] == 100
restart_fields = ('source_commit', 'report', 'qualified_planned_restarts', 'actual_graceful_exit_max_ms',
                  'stale_routes_rejected', 'durable_matches', 'outbox_rows', 'reward_receipts', 'parent_fd_deltas',
                  'zombie_room_member_bindings', 'owned_forced_kills', 'retained_startup_failure')
admission_fields = ('source_commit', 'case_reports', 'covered_roles', 'endpoint_observations',
                    'cutover_peak_ms', 'limit_ms')
evidence = {
    'commit': commit,
    'branch': 'codex/day42-tsan-normal',
    'source_digests': artifact(out / 'candidate-source.sha256'),
    'scope': dict(scope, evidence=artifact(scope_file)),
    'focused': focused,
    'optimized_tsan_normal': whole,
    'optimized_tsan_normal_build': artifact(out / 'full-build.log'),
    'passing_cancel_and_drain_cases': cancel,
    'prior_planned_restart_probe': {k: restart[k] for k in restart_fields},
    'prior_listener_cutoff_probe': {k: admission[k] for k in admission_fields},
    'allocation_source_traces': [artifact(out / name) for name in (
        'o1-allocation-sites.txt', 'default-allocation-sites.txt', 'release-queue-allocation-sites.txt')],
    'graph': graph_summary,
    'hardware_waivers_applied_to_this_run': [],
}
isolated_exit = out / 'full-o1-followup.exit'
if isolated_exit.exists():
    evidence['isolated_followup'], _ = ctest(out / 'full-o1-followup.log', isolated_exit, len(whole['failed']))
report = out / 'verification.json'
atomic_write(report, encode(evidence))
data['day42_replay_wait_and_normal_owner_followup'] = dict(evidence, report=artifact(report))
data['graph_status'] = (
    f'{graph_summary["status"]} at {commit}; {len(fresh)} Lobby and Archive test files analyzed; '
    f'last valid {graph_summary["baseline"]} preserved; domain uninitialized')
data['last_goal_turn_classification'] = (
    f'progress: committed Replay allocation witnesses and production-style Normal ACK test owners; '
    f'optimized normal TSan {whole["passed"]}/{whole["selected"]} with '
    f'{len(whole["runtime_tsan_reports"])} runtime reports')
if whole['failed']:
    data['next'] = ('Resolve remaining Day42 optimized TSan normal assertions: ' +
                    ', '.join(whole['failed']) + '. Continue Day45 multi-bot scale/rate tests and earlier software gates.')
else:
    data['next'] = ('Continue Day45 multi-bot scale/rate tests and remaining Day35–41 software gates. '
                    'Retain hardware-only exclusions and proven misses.')
data['previous_ledger_sha256'] = hashlib.sha256(original).hexdigest()
data['updated_unix_ns'] = time.time_ns()
data['updated_unix'] = data['updated_unix_ns'] // 1_000_000_000
assert ledger.read_bytes() == original
atomic_write(ledger, encode(data))
print(json.dumps(dict(commit=commit, focused={k: v['passed'] for k, v in focused.items()},
                      whole=whole, graph=graph_summary, report=artifact(report)), ensure_ascii=False))

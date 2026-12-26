from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys

out = Path(sys.argv[1]).resolve()
initial = Path(sys.argv[2]).resolve()
sys.path.insert(0, str(Path.cwd() / 'tools/load'))
from BusinessLoad import canonical, plan, Spec

def load(path):
    return json.loads(path.read_text())

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def artifact(path):
    return {'path': str(path), 'sha256': digest(path)}

def compare_action_trace(path, root_plan):
    observed = {}
    counts = Counter()
    for line in (path / 'cohorts.jsonl').open():
        terminal = json.loads(line)
        cohort = terminal['cohort']
        assert cohort not in observed
        counts[terminal['state']] += 1
        if terminal['state'] != 'passed':
            observed[cohort] = None
            continue
        result = terminal['result']
        local_plan, local_hash = plan(Spec(terminal['seed'], **{
            key: value for key, value in root_plan['spec'].items() if key != 'seed'}))
        assert result['plan_sha256'] == local_hash
        with (path / str(cohort) / 'requests.jsonl').open() as stream:
            requests = [json.loads(line) for line in stream]
        assert len(requests) == result['samples']['rows']
        assert all(req['outcome'] == 'ok' for req in requests)
        assert [req['bot'] for req in requests if req['phase'] == 'login'] == local_plan['login_order']
        assert [req['bot'] for req in requests if req['phase'] == 'resume'] == [local_plan['reconnect_bot']]
        inputs = sorted((req for req in requests if req['phase']=='inputs'), key=lambda req: req['event'])
        assert len(inputs) == local_plan['spec']['input_events']
        signature = []
        for expected, actual in zip(local_plan['inputs'], inputs):
            assert all(actual[key] == expected[key] for key in ('event', 'bot', 'sequence', 'window'))
            assert actual['input_status'] == 1 and actual['reply_received_ns'] is not None
            signature.append([actual[key] for key in ('event', 'bot', 'sequence', 'window', 'input_status')])
        observed[cohort] = (local_hash, signature, [window['normalized_outcomes_sha256']
                                                     for window in result['windows']])
    assert len(observed) == len(root_plan['arrivals'])
    return observed, dict(counts)

subprocess.run(['sha256sum', '--check', str(out / 'source.sha256')], check=True)
primary = {}
observed = []
for trial in ('first', 'repeat', 'steady'):
    result = load(out / trial / 'verification.json')
    summary = result['summary']
    path = out / trial / 'client'
    plan_file = load(path / 'plan.json')
    actual, counts = compare_action_trace(path, plan_file['plan'])
    assert hashlib.sha256(canonical(plan_file['plan']).encode()).hexdigest() == summary['plan_sha256']
    assert counts == summary['states']
    assert result['graceful'] and all(value == counts.get('passed', 0) for value in result['persisted'].values())
    assert result['hdr_check']['logs'] == 16, result['hdr_check']
    assert summary['sample_loss'] == 0
    observed.append(actual)
    primary[trial] = dict(verification=artifact(out / trial / 'verification.json'),
                          plan=artifact(path / 'plan.json'), result=result, benchmark=dict(
        scale=summary['planned_cohorts'], first_write_rate_hz=summary['measured_cohorts_per_second'],
        first_write_error=summary['arrival_rate_error_fraction'],
        input_rate_error=summary['worst_input_arrival_error_fraction']))
first, repeat, _ = primary.values()
assert first['result']['summary']['passed'] and repeat['result']['summary']['passed']
assert first['plan']['sha256'] == repeat['plan']['sha256'] and observed[0] == observed[1]
high_rate = load(initial / 'higher' / 'verification.json')
assert high_rate['summary']['planned_cohorts'] == 48
assert high_rate['summary']['states'] == {'business_failed': 30, 'passed': 18}
assert high_rate['summary']['request_outcomes']['not_sent_busy'] == 51
result = {
    'scope': 'Real ordinary public TCP load against independent private six-role stacks and PostgreSQL.',
    'pin': artifact(out / 'source.sha256'),
    'unit': load(out / 'unit-with-hdr.json'),
    'ctest': artifact(out / 'ctest.log'),
    'same_seed': {'seed': 1927, 'cohorts_compared': 12, 'reproducible': True,
                  'trace_scope': 'Planned event offsets and values, actually accepted input sequence per bot, Login and Resume choice. Poll counts are timed observations.',
                  'normalized_observation_sha256': hashlib.sha256(canonical(observed[0]).encode()).hexdigest()},
    'trials': primary,
    'higher_rate_preliminary_failure': {
        'verification': artifact(initial / 'higher' / 'verification.json'), 'result': high_rate,
        'pair_oracle_limitation': 'Preliminary SQL grouped numeric divisions before flooring. Final trials use integer grouping and independently validate the roster.'},
    'packet_capture': {'status': 'not collected; loopback capture permission denied',
                       'evidence': artifact(out / 'capture-access.log')},
    'hardware_waivers': [],
}
(out / 'verification.json').write_text(json.dumps(result, indent=2) + '\n')
for name, attempt in primary.items():
    data = attempt['result']['summary']
    print(name, data['passed'], data['states'], data['physical_samples'], data['scenarios'])
print(out / 'verification.json', digest(out / 'verification.json'))

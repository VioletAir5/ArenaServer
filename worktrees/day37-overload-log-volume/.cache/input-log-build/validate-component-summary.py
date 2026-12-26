import json
from pathlib import Path

root = Path('/home/wzt/ArenaServer/.cache/worktrees/day37-overload-log-volume/.cache/input-log-build')
def unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise AssertionError('duplicate JSON key')
        result[key] = value
    return result

def strict(raw):
    return json.loads(raw, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(AssertionError('nonfinite JSON')))
report = strict((root / 'positive-gateway-log-results.json').read_text())
assert report['tests'] == 16 and report['failures'] == 0 and report['errors'] == 0
cases = [case for suite in report['testsuites'] for case in suite['testsuite']
         if case['name'] == 'DrainedSummaryIsSingleBoundedCumulativeRecord']
assert len(cases) == 1
case = cases[0]
raw = case['summary_json']
s = strict(raw)
assert set(s) == {'schema_version','service','event','sample_window_ms','max_pairs_per_window',
                  'started','ended','pending','handler_events','retained_pairs','suppressed_pairs',
                  'invalid_events','log_failures','late_events','overflow','drained','replied','cancelled'}
assert s['schema_version'] == 1 and s['service'] == 'gateway'
assert s['event'] == 'gateway_room_input_log_summary'
assert s['sample_window_ms'] == 1000 and s['max_pairs_per_window'] == 2
codes = {'0','1001','1002','1003','1004','1005','1006','2001','2002','9000'}
assert set(s['replied']) == codes and set(s['cancelled']) == codes
for value in (*s['replied'].values(), *s['cancelled'].values()):
    assert type(value) is int and 0 <= value < (1 << 64)
assert s['started'] == s['ended'] == 18 and s['pending'] == 0
assert s['retained_pairs'] == 3 and s['suppressed_pairs'] == 15
assert sum(s['replied'].values()) + sum(s['cancelled'].values()) == s['ended']
assert s['replied']['1005'] == 17 and s['cancelled']['0'] == 1
assert s['handler_events'] == s['invalid_events'] == s['log_failures'] == s['late_events'] == 0
assert s['drained'] is True and s['overflow'] is False
assert len(raw.encode()) < 2048 and raw.count('\n') == 1
result = dict(scope='component summary only; not closed public-run acceptance',
              tests=report['tests'], failures=report['failures'], strict_json=True,
              summary_bytes=len(raw.encode()), conservation=True,
              policy_state_bytes=int(case['policy_state_bytes']), ticket_bytes=int(case['ticket_bytes']))
(root / 'component-summary-check.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result, sort_keys=True))

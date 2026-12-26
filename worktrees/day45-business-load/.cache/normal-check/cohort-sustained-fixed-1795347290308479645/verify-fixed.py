from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

out, original, current, before = (Path(s).resolve() for s in sys.argv[1:])

def load(path):
    return json.loads(path.read_text())

def ref(path):
    return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())

def cpu(trial):
    path = trial/'pidstat.log'
    marks = []
    for line in path.read_text().splitlines():
        fields = line.split()
        if len(fields) == 10 and fields[0].count(':') == 2 and fields[-1] == 'python':
            try:
                marks.append(float(fields[7]))
            except ValueError:
                continue
    return dict(poll_count=len(marks), max_one_second_cpu_pct=max(marks) if marks else None, raw=ref(path))

def trial_record(path, tag):
    trial = path/tag
    report = load(trial/'verification.json')
    summary = report['summary']
    assert report['graceful'] is True
    assert summary['planned_cohorts'] == summary['terminal_cohorts']
    assert report['persisted']['matches'] == report['persisted']['matched_expected_pair']
    assert report['persisted']['matches'] == report['persisted']['committed_settlements'] == report['persisted']['outbox_rows']
    assert report['persisted']['matches'] >= summary['states']['passed']
    assert summary['sample_loss'] == 0 and summary['scenario_count_gate'] is False
    assert report['hdr_check']['logs'] == 16
    return dict(report=ref(trial/'verification.json'), data=report, pidstat=cpu(trial),
                timing=ref(trial/'input-timing-diagnosis.json'), durable_tick_spacing=ref(trial/'durable-tick-spacing.json'))

subprocess.run(['sha256sum','--check',str(out/'source.sha256')], check=True)
unit=load(out/'unit-with-hdr.json')
assert unit['passed'] and unit['cases'] == 11 and unit['skipped'] == 0
assert '100% tests passed' in (out/'ctest.log').read_text()
assert 'AssertionError: -1e-09 not greater than 0' in (out/'old-clock-control.log').read_text()
source = before/'sustained/client/cohorts.jsonl'
old_rows = [json.loads(line) for line in source.open()]
old_counts = Counter(row['state'] for row in old_rows)
assert old_counts == {'passed':47, 'business_failed':1}
old_bad = next(row for row in old_rows if row['state']=='business_failed')
old_bad_path = before/'sustained/client'/str(old_bad['cohort'])/'requests.jsonl'
rows = [json.loads(line) for line in old_bad_path.open()]
old_events = [row for row in rows if row['phase'] == 'inputs']
assert old_bad['result']['reason'] == 'client_or_protocol_failure'
assert len(old_events) == 8 and all(row['outcome'] == 'ok' for row in old_events)
assert load(before/'sustained/client-exit.json')['returncode'] == 2
old_processes = load(before/'sustained/fixture.json')
assert old_processes['cluster_cleaned'] and len(old_processes['shutdowns'])==6

cross = {name:trial_record(current,name) for name in ('steady','balanced')}
retest = trial_record(out, 'sustained')
final = retest['data']['summary']
assert final['planned_cohorts'] == 48 and final['planned_cohorts_per_second'] == 0.5
assert load(out/'sustained/client/plan.json') == load(before/'sustained/client/plan.json')
if final['passed']:
    assert final['physical_samples'] == sum(final['request_outcomes'].values())
    assert final['planned_inputs_sampled'] == 48*8 and final['planned_inputs_not_armed']==0
    assert all(scope['succeeded']==scope['planned'] and scope['failed']==scope['not_started']==0
               for scope in final['scenarios'].values())

summary = {'stage':'fixed_clock_same_profile_retest', 'unit':unit, 'ctest':ref(out/'ctest.log'),
           'source_digests':ref(out/'source.sha256'),
           'clock_control': {'failure_on_old_source':ref(out/'old-clock-control.log'),
                             'retry_wait_logic':'one clock observation per loop iteration'},
           'prior_sustained_failed_export':{'terminal_trace':ref(source), 'raw_affected_inputs':ref(old_bad_path),
                'replies_all_ok':len(old_events),'classification_kept':'client_or_protocol_failure',
                'failure_report':ref(before/'sustained/client-exit.json'),
                'cleaned':True,'cohorts_completed':47},
           'primary_multi_cohort':ref(original/'verification.json'),
           'cross_validation_current_release':cross, 'sustained_same_profile_retest':retest,
           'packet_capture':load(original/'verification.json')['packet_capture'],
           'hardware_waivers':[], 'full_10000_gate':False}
(out/'verification.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps({k:final[k] for k in ('passed','states','scenarios','physical_samples',
       'arrival_rate_error_fraction','worst_input_arrival_error_fraction','sample_loss',
       'process_cpu_fraction_of_one_core','shared_host_cpu_busy_fraction',
       'successful_scenario_latency_ns','client_peak_rss_bytes')}))
print(ref(out/'verification.json'))

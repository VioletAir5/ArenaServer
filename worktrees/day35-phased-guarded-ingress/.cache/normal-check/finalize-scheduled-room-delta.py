from pathlib import Path
import hashlib
import json
import os
import subprocess
import time

support = Path(__file__).resolve().parent
source = support.parents[1]
repository = source.parents[2]
ledger_path = repository / '.cache/64day-progress.json'

def load(path):
    return json.loads(path.read_bytes())

def pin(path):
    return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}

def put(path, data):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + chr(10))
    os.replace(temporary, path)

candidate = load(support / 'public-candidate.json')
run = Path(candidate['run'])
fixture = Path(candidate['root'])
proof = run / 'evidence.json'
evidence = load(proof)
audit = run / 'runtime-audit-formation.json'
runtime = load(audit)
status = evidence['public_result']
health = run / 'read-only-health-audit.json'
coverage = run / 'monotonic-durable-tick-audit.json'
metrics = support / 'scheduled-room-delta-binary-measurement.json'
assert evidence['controller_reaped'] and evidence['controller_birth_remaining'] is None
assert runtime['fixture_closed'] and runtime['all_known_owned_births_gone']
assert not status['cleanup_errors'] and evidence['resources_before']==evidence['resources_after']
assert pin(proof)['sha256']==runtime['evidence_sha256']
assert not subprocess.check_output(['git','-C',str(source),'status','--porcelain'], text=True)
assert subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'], text=True).strip()==evidence['source_commit']
ledger = load(ledger_path)
active = ledger['day35_phased_guarded_ingress']['scheduled_room_delta']
assert active['source_commit']==evidence['source_commit'] and active['controller']['evidence']==str(proof)
prior = load(support / 'day35-owner-and-mux-comparison.json')['candidate']
prior_debt_path = Path(active['prior_baseline_before_hot_debt']['path'])
assert pin(prior_debt_path)==active['prior_baseline_before_hot_debt']
prior_debt = load(prior_debt_path)
assert prior_debt['source_commit']==prior['source']

summary = {
    'source_commit':active['source_commit'],
    'release':active['release'],
    'normal_test_total':active['normal_test_total'],
    'six_role_smoke':active['six_role_smoke'],
    'unchanged_capacity_profile':True,
    'original_gate':{'normal_rooms':1000,'hot_rooms':1,'hot_offers_in_60_seconds':6000000,
                     'normal_final_wal_ack_samples':1200000,'normal_final_wal_ack_p99_upper_ns':10000000,
                     'tail_seconds':30},
    'previous_full_measurement':prior,
    'previous_hard_pre_hot_backlog_bound':prior_debt['before_hot_scheduled_debt_lower_bound'],
    'first_attempt':active['first_attempt'],
    'retry':{
        'evidence':pin(proof), 'runtime_audit':pin(audit), 'health_audit':pin(health),
        'controller_exit_code':evidence['rc'], 'controller_elapsed_seconds':evidence['elapsed_seconds'],
        'owned_fixture_reaped':True, 'phase':status['phases'][-1],
        'room_phase_counts':runtime['phase_counts'],
        'setup_failure':status.get('setup_failure'),
        'public_setup_request_outcomes':runtime['public_requests'],
        'sampled_service_peak_rss_bytes':status.get('rss_peak_observed_bytes'),
        'gateway_connections':status.get('gateway_admission',runtime['gateway_admission']),
        'observer_whole_heap_gate_qualified':status['observer_heap_qualified'],
    },
    'graph':{'state':'failed/pending','preflight':active['graph_preflight'],
             'last_valid_source_commit':'b51956d9053cf06b0daa23b552409441b8603bc8',
             'strict_parse_failures':40,'scope':'Lobby scheduled publication, cutoff authorization and monotonic logging'},
    'remaining':['1,200,000 original due final ACKs and qualified P99 at or below 10 ms',
                 '6 million exact HOT Authority offers in original window',
                 'Observer heap and per-round budget qualification'],
}
result=summary['retry']
if status['phases'][-1]=='tail-complete':
    binary = load(metrics)
    assert binary['controller_evidence_sha256']==result['evidence']['sha256']
    assert pin(coverage)['sha256'] and load(coverage)['evidence_sha256']==result['evidence']['sha256']
    tick = load(coverage)
    normal, hot = binary['normal_artifact'], binary['hot_artifact']
    assert normal['decoded'] and hot['decoded']
    result.update(measurement=pin(metrics), monotonic_tick_diagnostics=pin(coverage),
                  hot_confirmed_in_window=hot['confirmed_in_window'],
                  hot_authority_offers_per_second=hot['mean_authority_offers_per_second_in_measurement'],
                  ordinary_eligible_ack=normal['status_seen'], ordinary_expected_ack=normal['expected_samples'],
                  ordinary_qualified_p99_ns=normal['qualified_original_p99_upper_ns'],
                  pre_hot_backlog_lower_bound=tick['before_hot_scheduled_debt_lower_bound'],
                  published_actor_tick_events=tick['monotonic_published_actor_ticks']['durably_published_tick_events'],
                  public_writes=status['public_counts']['written'], public_replies=status['public_counts']['replies'],
                  public_input_reply_code_counts=runtime['room_input_log_summary']['replied'],
                  gateway_private_mux_rejected=runtime['room_input_mux']['gateway']['requests']-runtime['room_input_mux']['gateway']['admitted'],
                  hot_authority_capacity_rejected=hot['api_rejected'])
else:
    result.update(measurement=None, ordinary_eligible_ack=None, hot_confirmed_in_window=None)
summary['formal_acceptance']=status['full_day35_acceptance']
assert not summary['formal_acceptance'], 'Re-audit completed original gates before writing remaining gaps'
report=support / 'day35-scheduled-room-delta-comparison.json'
put(report,summary)
active['controller'].update(status='terminal-and-reaped', exit_code=evidence['rc'],
                            evidence_sha256=result['evidence']['sha256'],
                            elapsed_seconds=evidence['elapsed_seconds'], all_owned_resources_closed=True)
active.update(formal_acceptance=status['full_day35_acceptance'], retry_formal_report=pin(report))
ledger['next']='Use the confirmed pre-HOT tick debt and the mixed-load results to reduce repeated Coordinator work and measure private HOT offer credit residency under the unchanged acceptance gates.'
ledger['previous_ledger_sha256']=pin(ledger_path)['sha256']
ledger['updated_unix_ns']=time.time_ns()
ledger['updated_unix']=ledger['updated_unix_ns']//10**9
put(ledger_path,ledger)
print(pin(report),pin(ledger_path))
print(json.dumps({k:result.get(k) for k in ['phase','room_phase_counts','setup_failure','hot_authority_offers_per_second','ordinary_eligible_ack',
     'ordinary_qualified_p99_ns','pre_hot_backlog_lower_bound','published_actor_tick_events','sampled_service_peak_rss_bytes','gateway_connections',
     'gateway_private_mux_rejected','hot_authority_capacity_rejected']}))

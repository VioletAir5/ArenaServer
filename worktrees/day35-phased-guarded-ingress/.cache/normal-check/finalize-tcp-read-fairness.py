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
proof = run / 'evidence.json'
evidence = load(proof)
audit = run / 'runtime-audit-formation.json'
runtime = load(audit)
status = evidence['public_result']
health = run / 'read-only-health-audit.json'
coverage = run / 'monotonic-durable-tick-audit.json'
metrics = support / 'tcp-read-fairness-binary-measurement.json'
ledger = load(ledger_path)
active = ledger['day35_phased_guarded_ingress']['tcp_read_fairness']
prior_path = Path(active['prior_formal_comparison']['path'])
assert pin(prior_path)==active['prior_formal_comparison']
prior = load(prior_path)

assert evidence['controller_reaped'] and evidence['controller_birth_remaining'] is None
assert runtime['fixture_closed'] and runtime['all_known_owned_births_gone']
assert not status['cleanup_errors'] and evidence['resources_before']==evidence['resources_after']
assert pin(proof)['sha256']==runtime['evidence_sha256']
assert not subprocess.check_output(['git','-C',str(source),'status','--porcelain'],text=True)
assert subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()==evidence['source_commit']
assert active['source_commit']==evidence['source_commit'] and active['controller']['evidence']==str(proof)
assert len(load(health)['pairs_after_startup_before_observed_drain'])>=1
graph=load(Path(active['graph_preflight']['path']))
assert graph['sourceCommit']==evidence['source_commit'] and graph['baselinePreserved']

data = {
    'source_commit':active['source_commit'],
    'release':active['release'],
    'normal_test_total':active['normal_test_total'],
    'six_role_smoke':active['six_role_smoke'],
    'unchanged_wide_count_envelope':{'total_mux':768,'pending_offer':704,'durable_result':64,'directional_outbox_bytes':262144},
    'original_gate':prior['original_gate'],
    'previous_full_measurement':prior['candidate'],
    'candidate':{
        'evidence':pin(proof), 'runtime_audit':pin(audit), 'health_audit':pin(health),
        'controller_exit_code':evidence['rc'], 'controller_elapsed_seconds':evidence['elapsed_seconds'],
        'owned_fixture_reaped':True, 'phase':status['phases'][-1],
        'room_phase_counts':runtime['phase_counts'], 'setup_failure':status.get('setup_failure'),
        'public_setup_request_outcomes':runtime['public_requests'],
        'sampled_service_peak_rss_bytes':status.get('rss_peak_observed_bytes'),
        'gateway_connections':status.get('gateway_admission',runtime['gateway_admission']),
        'observer_whole_heap_gate_qualified':status['observer_heap_qualified'],
    },
    'graph':{'state':graph['status'],'preflight':active['graph_preflight'],
             'last_valid_source_commit':graph['baselineCommit'],
             'strict_parse_failures':sum(row.get('evidence',{}).get('status')=='failed' for row in graph['analyses'].values()),
             'scope':'Gateway TCP dispatch and lifetime regression test'},
    'formal_acceptance':status['full_day35_acceptance'],
}
result=data['candidate']
if status['phases'][-1]=='tail-complete':
    binary = load(metrics)
    assert binary['controller_evidence_sha256']==result['evidence']['sha256']
    tick = load(coverage)
    assert tick['evidence_sha256']==result['evidence']['sha256']
    normal, hot = binary['normal_artifact'], binary['hot_artifact']
    assert normal['decoded'] and hot['decoded']
    result.update(measurement=pin(metrics),monotonic_tick_diagnostics=pin(coverage),
                  setup_seconds=status['cohort_elapsed_ns']/1e9,
                  hot_confirmed_in_window=hot['confirmed_in_window'],
                  hot_authority_offers_per_second=hot['mean_authority_offers_per_second_in_measurement'],
                  ordinary_eligible_ack=normal['status_seen'],ordinary_expected_ack=normal['expected_samples'],
                  ordinary_qualified_p99_ns=normal['qualified_original_p99_upper_ns'],
                  pre_hot_backlog_lower_bound=tick['before_hot_scheduled_debt_lower_bound'],
                  published_actor_tick_events=tick['monotonic_published_actor_ticks']['durably_published_tick_events'],
                  public_writes=status['public_counts']['written'],public_replies=status['public_counts']['replies'],
                  public_transport_complete=status['public_transport_complete'],
                  gateway_input_admission=runtime['room_input_admission']['gateway'],
                  public_input_reply_code_counts=runtime['room_input_log_summary']['replied'],
                  gateway_private_mux_rejected=runtime['room_input_mux']['gateway']['requests']-runtime['room_input_mux']['gateway']['admitted'],
                  hot_authority_capacity_rejected=hot['api_rejected'])
    gateway_log, = (Path(candidate['root'])/'logs').glob('gateway-*-0.log')
    with gateway_log.open() as stream:
        records = [line.strip() for line in stream if line.startswith('gateway_room_input_offer_credit ')]
    record, = records
    credit = {key:int(value) for key,value in (field.split('=', 1) for field in record.split()[1:])}
    assert credit['acquired']==runtime['room_input_mux']['gateway']['admitted']
    assert credit['decided']+credit['drained']==credit['acquired']
    assert 0 <= credit['peak_pending'] <= 704
    assert 0 <= credit['max_residence_ns'] <= credit['residence_ns']
    native_rejections=credit['active_full']+credit['offer_full']+credit['outbox_full']
    assert native_rejections <= result['gateway_private_mux_rejected']
    result.update(offer_credits=credit,native_capacity_rejected=native_rejections,
                  mean_decided_offer_residence_ns=credit['residence_ns']/credit['decided'] if credit['decided'] else None,
                  scope_of_offer_residence='Gateway native acquisition to the first correlated peer admission or terminal response, including decisions in the final drain.')
    baseline=prior['candidate']
    data['changes_observed']={
        'setup_seconds':result['setup_seconds']-load(Path(baseline['evidence']['path']))['public_result']['cohort_elapsed_ns']/1e9,
        'authority_hot_offers_per_second':result['hot_authority_offers_per_second']-baseline['hot_authority_offers_per_second'],
        'ordinary_published_actor_ticks_in_load':result['published_actor_tick_events']['load']-baseline['published_actor_tick_events']['load'],
        'ordinary_original_due_ack_count':result['ordinary_eligible_ack']-baseline['ordinary_eligible_ack'],
        'pre_hot_ordinary_debt_lower_bound_median_ticks':result['pre_hot_backlog_lower_bound']['median']-baseline['pre_hot_backlog_lower_bound']['median'],
    }
else:
    result.update(measurement=None,ordinary_eligible_ack=None,hot_confirmed_in_window=None)
report=support/'day35-tcp-read-fairness-comparison.json'
put(report,data)
active['controller'].update(status='terminal-and-reaped',exit_code=evidence['rc'],
                            evidence_sha256=result['evidence']['sha256'],
                            elapsed_seconds=evidence['elapsed_seconds'],all_owned_resources_closed=True)
active.update(formal_acceptance=status['full_day35_acceptance'],formal_comparison=pin(report))
if not data['formal_acceptance']:
    ledger['next']='Reduce the independently measured shortage of ordinary tick-bearing WAL commit cadence during warmup, and use new offer-credit evidence to target any remaining HOT queue pressure.'
ledger['previous_ledger_sha256']=pin(ledger_path)['sha256']
ledger['updated_unix_ns']=time.time_ns()
ledger['updated_unix']=ledger['updated_unix_ns']//10**9
put(ledger_path,ledger)
print(pin(report),pin(ledger_path))
print(json.dumps({k:result.get(k) for k in ['phase','setup_seconds','room_phase_counts','setup_failure','hot_authority_offers_per_second',
    'ordinary_eligible_ack','ordinary_qualified_p99_ns','pre_hot_backlog_lower_bound','published_actor_tick_events',
    'sampled_service_peak_rss_bytes','gateway_connections','gateway_private_mux_rejected','hot_authority_capacity_rejected']}))
print(data.get('changes_observed'))
print(result.get('offer_credits'),result.get('mean_decided_offer_residence_ns'))

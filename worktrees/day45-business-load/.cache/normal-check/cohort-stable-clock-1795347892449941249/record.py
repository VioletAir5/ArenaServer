from collections import Counter
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import time

stable, reuse, stage, full, old = (Path(text).resolve() for text in sys.argv[1:])
workspace = Path.cwd()
root = workspace.parents[2]
ledger = root/'.cache/64day-progress.json'

def read(path):
    return json.loads(path.read_text())

def ref(path):
    return {'path':str(path), 'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}

def state(path, group):
    return read(path/group/'verification.json')

def completed_profile(path, group):
    current = state(path, group)
    settings = read(path/group/'client/plan.json')
    assert current['graceful'] and current['summary']['terminal_cohorts']==len(settings['plan']['arrivals'])
    assert current['summary']['sample_loss']==0
    return {
        'report':ref(path/group/'verification.json'),
        'plan':ref(path/group/'client/plan.json'),
        'slot_spec':settings['plan']['spec'],
        'outcome':current,
        'input_diagnosis':ref(path/group/'input-timing-diagnosis.json'),
        'durable_ack_spacing':ref(path/group/'durable-tick-spacing.json')
    }

assert not subprocess.check_output(['git','status','--porcelain'],text=True)
commit=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
wall=read(stable/'wall-clock-verification.json')
assert wall['completed']==48 and wall['matched_test_plan'] and wall['unchanged_security_validation']
stable_profile=completed_profile(stable,'sustained')
normal_current=state(old,'steady')
reuse_profile=completed_profile(reuse,'steady')
timed_profile=completed_profile(stage,'steady')
assert normal_current['binary_pin']==reuse_profile['outcome']['binary_pin']==timed_profile['outcome']['binary_pin']
assert reuse_profile['plan']['sha256']==timed_profile['plan']['sha256']==ref(old/'steady/client/plan.json')['sha256']
variants={ 'default':normal_current['summary']['states'],
           'connection_reuse':reuse_profile['outcome']['summary']['states'],
           'stable_clock_with_stage_timing':timed_profile['outcome']['summary']['states']}
assert [variant['passed'] for variant in variants.values()]==[18,21,19]
timing=read(stage/'steady/formation-timing.json')
journal=timing['journal']
sync=journal['append_sync']
assert sum(sync['buckets']) == sync['count'] == journal['committed'] == 10633
assert sync['buckets'][2]==5618 and sync['max_ns']==17575943
assert all(journal[field]['max_ns'] < 1_000_000
           for field in ('worker_queue','writer_preparation','append_write','owner_delivery'))
assert all(batch['publication']['max_ns'] < 1_000_000 for batch in timing['authority_batches'].values())
assert timing['data_byte_rejected']==0
live=read(full/'latest-live-check.json')
first=read(full/'first-live-check.json')
assert first['state']==live['state']=='live'
assert first['processes'].keys()==live['processes'].keys()=={'harness','client'}
assert all(first['processes'][key]['pid']==live['processes'][key]['pid']
           and first['processes'][key]['start_ticks']==live['processes'][key]['start_ticks']
           for key in first['processes'])
assert live['planned_admissions']==10000 and live['source_commit']==commit
assert live['terminal_records_written'] >= first['terminal_records_written'] > 0
prior=ledger.read_bytes()
data=json.loads(prior)
data['day45_wall_clock_and_long_run']={
    'confined_to_private_normal_validation':True,
    'replay_sources_unchanged_since_commit':commit,
    'source_pin':ref(stable/'source.sha256'),
    'host_wall_clock':{'report':ref(stable/'wall-clock-verification.json'),'offset_change_ns':wall['inferred_host_clock_offset_change_ns'],
                       'prior_host_clock_case_retained':True,'common_clock_no_skew_allowance':True},
    'stable_same_profile':stable_profile,
    'high_rate_comparison':{'states':variants,'reuse':reuse_profile,
                            'reuse_settings':{'ARENA_ROOM_RPC_IDLE_CONNECTIONS':64,
                                              'ARENA_ROOM_RPC_CONNECTION_REUSE':1},'stages':timed_profile,
                            'formation_timing':ref(stage/'steady/formation-timing.json'),
                            'journal_sync_count':sync['count'],'journal_sync_5_to_10_ms':sync['buckets'][2],
                            'journal_max_sync_ns':sync['max_ns'],
                            'diagnostic_conclusion':'Per-append sync dominates the measured journal phase; measured high-rate failure remains. Existing bounded reuse alone is insufficient.'},
    'full_run':{'execution_session':23025, 'start':ref(full/'first-live-check.json'),
                'latest':ref(full/'latest-live-check.json'),'snapshot':live,
                'source_pins':ref(full/'source.sha256'), 'profile':ref(full/'run.py'),
                'observer':ref(full/'progress.py'),'status':'active, acceptance result pending'},
    'hardware_waivers_used':[],
    'unresolved':['10,000 successful operations per scenario in full acceptance','higher-rate sustained tick performance',
                  'header-only packet capture blocked by Linux permissions'],
}
entry=data['day45_wall_clock_and_long_run']
evidence=stable/'day45-continuation-verification.json'
evidence.write_text(json.dumps(entry,indent=2,ensure_ascii=False)+'\n')
entry['report']=ref(evidence)
data['last_goal_turn_classification']=(
    'progress: proved the local wall-clock rejection and ran a 48/48 controlled validation; '
    'compared 96-cohort reuse and Authority timing and started the long-run test with confirmed real terminal records')
data['next']=(
    'Observe existing Day45 full run using exec session 23025 or verify exact process start ticks before deciding how to proceed. '
    'Verify full persisted and scenario counts, CPU, arrival rate, sample reconciliation and HDR after process completion. '
    'Advance independent Day46 tools and other remaining normal gates without disturbing active measurements.')
data['previous_ledger_sha256']=hashlib.sha256(prior).hexdigest()
data['updated_unix_ns']=time.time_ns()
data['updated_unix']=data['updated_unix_ns']//1_000_000_000
temporary=ledger.with_name(f'{ledger.name}.{os.getpid()}.tmp')
with temporary.open('x') as handle:
    handle.write(json.dumps(data,indent=2,ensure_ascii=False)+'\n')
assert ledger.read_bytes()==prior
os.replace(temporary,ledger)
print(json.dumps(dict(verified_wall_offset_ns=wall['inferred_host_clock_offset_change_ns'],
                      stable_matched=wall['completed'],variants=variants,
                      full_dir=live['active_or_terminal_directories'],full_completed=live['states'],
                      full_summary_present=live['artifact_summary_present'],report=ref(evidence))))

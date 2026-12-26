from pathlib import Path
import hashlib,json
root=Path.cwd();base=root/'.cache/day34-real';out=base/'restart-renewal';p=base/'discovery-live-20261104-105027/live-clock.json';m=json.loads(p.read_text());report=json.loads((p.parent/'report.json').read_text());fix=json.loads((out/'service-stack-clock-fix.json').read_text())
samples=m['clock_samples'];first=next(i for i,x in enumerate(samples) if x['ahead_ms']>300)
wire={role:dict(**row,already_expired_before_send_ms=row['kernel_civil_before_send_ms']-row['request_deadline_ms']) for role,row in m['room_wire_probes'].items()}
a=dict(scope='Confirmed native Room RPC deadline failure during an ordinary-prefix cache-only diagnostic; source unchanged before capture',
 original_readiness_timeout_preserved=str(base/'interrupted-remainder-20261104-103241/discovery-red-preserved/audit.json'),
 causal_claim='Missing shared test civil-clock environment makes Room deadlines compare different clock origins after a real host CLOCK_REALTIME jump. This directly proves the captured later route-switch failure; the earlier no-ready restore failure had no live clock snapshot.',
 failed_case=report['current_case'],error=report['error'],network_responses=wire,
 kernel_ahead_lower_ms=m['minimum_unpreloaded_ahead_ms'],kernel_ahead_upper_ms=m['maximum_unpreloaded_ahead_ms'],
 sample_count=len(samples),sample_min_ms=min(x['ahead_ms'] for x in samples),sample_max_ms=max(x['ahead_ms'] for x in samples),
 first_jump_window=samples[max(0,first-2):first+3],role_clock_environment=m['role_clock_environment'],
 red_fixture_source_sha256=report['source_hashes']['tests/lobby/ServiceStackFixture.py'],fixture_fix=fix,
 same_fixture_before_fix=report['source_hashes']['tests/lobby/ServiceStackFixture.py']==fix['before_sha256'],
 clock_rate_or_monotonic_modified=False,raw_request_budget_changed=False,production_source_modified=False,
 captured_sha256={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in (p,p.parent/'report.json')},
 normal_full_discovery='pending in '+str(base/'discovery-normal-20261104-105325'),
 cleanup={key:report.get(key) for key in ('cluster_cleaned','parent_fd_baseline','parent_fd_final','forced_kills','cleanup_error')})
(out/'clock-root-cause-audit.json').write_text(json.dumps(a,indent=2)+'\n')
print(json.dumps({key:a[key] for key in ('same_fixture_before_fix','sample_count','sample_min_ms','sample_max_ms','network_responses','cleanup')},indent=2))
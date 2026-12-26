from pathlib import Path
import json,hashlib
root=Path.cwd();out=root/'.cache/day34-real/restart-renewal';out.mkdir(parents=True,exist_ok=True)
p=root/'build/tests/lobby/service-restart-report.json';r=json.loads(p.read_text())
(out/'original-red-report.json').write_bytes(p.read_bytes())
attempts=r['raw_attempts']; final=[x for x in attempts if x['logical'].startswith('final/')]
logdir=Path(r['logs']);(out/'original-red-logs').mkdir(exist_ok=True)
for role in ('gateway','auth','lobby'):
 p=logdir/(role+'-31.log')
 if p.exists():(out/'original-red-logs'/p.name).write_bytes(p.read_bytes())
last_login={}
for name in ('alice','bob'):
 key=f'window/75/reconnect/{name}'
 last_login[name]=next(x for x in reversed(attempts) if x['logical']==key and x['kind']=='login' and x['status']=='OK')
audit=dict(scope='Preserved RED ordinary ServiceRestartAcceptance, not a completed full suite',
 normal_test_seconds=511.22,passed=r['passed'],error=r['error'],current_case=r['current_case'],
 all_75_fault_windows_passed=all(x['passed'] for x in r['fault_windows']),restarts=r['restart_totals'],
 availability=r['availability'],last_successful_login=last_login,last_attempts=attempts[-10:],
 unfinished_final=[x for x in r['logical_operations'] if x['id'].startswith('final/')],
 evidence=dict(public_code='shared/proto/envelope.proto: ERR_UNAUTHENTICATED = 1003',
  ttl='services/auth/include/auth/JwtTokens.h: std::chrono::minutes(5)',
  expiry_check='services/auth/src/JwtTokens.cpp: expires <= current rejects',
  test_clock='RunWithClock/ClockShim uses same-rate CLOCK_MONOTONIC; no clock acceleration'),
 resources={k:r[k] for k in ('forced_kills','parent_fd_baseline','parent_fd_final','remaining_owned_processes','cluster_cleaned','sanitizer_diagnostics')},
 original_report_sha256=hashlib.sha256((out/'original-red-report.json').read_bytes()).hexdigest())
(out/'red-audit.json').write_text(json.dumps(audit,indent=2)+'\n')
p=root/'tests/lobby/ServiceRestartAcceptanceTest.py';s=p.read_text().replace("('Before the signed 300-second credential has 60 seconds left, '\n                    'complete a real TOKEN handoff", "('When at most 60 seconds remain on the signed 300-second credential, '\n                    'complete a real TOKEN handoff before expiry")
s=s.replace('# This exact original proof and nonce stay unchanged through all\n            # unknown-ACK retries/transport repairs belonging to this window.', '# The original proof and nonce stay unchanged through unknown-ACK\n            # retries until that login and its room verification complete.')
p.write_text(s)
print(str(out/'red-audit.json'))
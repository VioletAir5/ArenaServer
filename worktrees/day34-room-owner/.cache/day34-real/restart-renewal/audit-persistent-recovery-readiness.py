from pathlib import Path
import hashlib,json,re,time
root=Path.cwd();report_path=root/'build/tests/storage/persistent-gateway-report.json';r=json.loads(report_path.read_text())
out=root/'.cache/day34-real'/('persistent-recovery-readiness-red-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
(out/'report.json').write_bytes(report_path.read_bytes());logs=Path(r['logs']);dest=out/'logs';dest.mkdir();copies={}
for role,pids in r['owned_child_pids'].items():
 for serial,pid in enumerate(pids,1):
  name=f'{role}-{serial}.log';p=logs/name
  if p.is_file():
   data=p.read_bytes();(dest/name).write_bytes(data)
   copies[name]=dict(actual_owned_pid=pid,sha256=hashlib.sha256(data).hexdigest())
gateway=(dest/'gateway-2.log').read_text()
rejections=dict((k,int(v)) for k,v in re.findall(r'connection_rejections reason=(\w+) count=(\d+)',gateway))
admission=next(line for line in gateway.splitlines() if line.startswith('connection_admission '))
last_events=[line for line in gateway.splitlines() if 'event=request_' in line][-12:]
audit=dict(scope='read-only actual PersistentGatewayJourney failure during the focused ordinary pair; no rerun or edit',
 failed_case=r['current_case'],error=r['error'],passed_cases=[x['name'] for x in r['cases']],
 gateway_admission=admission,protocol_rejections=rejections,last_gateway_events=last_events,
 actual_owned_pids=r['owned_child_pids'],copied_current_role_logs=copies,
 excluded_stale_logs=[p.name for p in logs.iterdir() if p.name not in copies],
 concrete_failure_candidate='crash_recovery: first Lobby SIGKILL/restart completed locally, then connect(True) races the independently sampled Gateway readiness; one not_ready admission rejection precedes a new public request trace.',
 source_path='tests/storage/PersistentGatewayTest.py::crash_recovery children[lobby].start -> alice.close -> connect(restart == 0) -> TOKEN login',
 ownership_contract='ServiceChild.start waits only the selected role listening and its own HTTP ready; Gateway caches transitive readiness on a separate bounded periodic RPC probe.',
 verification_limit='No traceback was recorded by PersistentGatewayTest.main, so exact throwing frame is inferred from the executed prefix, one rejected admission, absence of a new request trace, and completion of only one of two injected Lobby restarts.',
 resource_cleanup={k:r.get(k) for k in ('forced_kills','parent_fd_baseline','parent_fd_final','cluster_cleaned','cleanup_errors','cleanup_error')})
(out/'audit.json').write_text(json.dumps(audit,indent=2)+'\n');print(json.dumps(dict(output=str(out),admission=admission,protocol_rejections=rejections,
 excluded_stale_logs=audit['excluded_stale_logs'],current_log_count=len(copies)),indent=2))
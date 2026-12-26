from pathlib import Path
import hashlib,json,subprocess,time
root=Path.cwd();out=root/'.cache/day34-real'/('discovery-live-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
inv=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True))
cmd=next(t['command'] for t in inv['tests'] if t['name']=='RuntimeConfigDiscovery').copy()
i=next(i for i,x in enumerate(cmd) if x.endswith('/ConfigDiscoveryIntegrationTest.py'))
cmd[i]=str(root/'.cache/day34-real/restart-renewal/discovery-live.py')
cmd[cmd.index('--report')+1]=str(out/'report.json');cmd.extend(['--through','no_ready_nodes_no_fallback_and_reversible_quiesce'])
(root/'.cache/day34-real/restart-renewal/live-command.json').write_text(json.dumps(cmd,indent=2)+'\n')
print(json.dumps(dict(starting='cache-only live readiness diagnostic',output=str(out))),flush=True)
with (out/'run.log').open('w') as log:r=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=100)
print(json.dumps(dict(exit_code=r.returncode,output=str(out))),flush=True)
if (out/'live-clock.json').exists():
 m=json.loads((out/'live-clock.json').read_text());print(json.dumps({k:m[k] for k in ('current_case','minimum_unpreloaded_ahead_ms','maximum_unpreloaded_ahead_ms','room_wire_probes')},indent=2))
if (out/'gdb-lobby.log').exists():print((out/'gdb-lobby.log').read_text()[-12000:])
raise SystemExit(r.returncode)
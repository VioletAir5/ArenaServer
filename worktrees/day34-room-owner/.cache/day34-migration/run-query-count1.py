from pathlib import Path
import subprocess,json,time,hashlib
root=Path.cwd();out=root/'.cache/day34-migration'/('query-count1-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
cmd=json.loads((root/'.cache/day34-migration/real-count1-1/command.json').read_text())['command']
cmd[cmd.index('--report')+1]=str(out/'report.json')
(out/'command.json').write_text(json.dumps(cmd,indent=2)+'\n');start=time.monotonic()
print(json.dumps(dict(starting='diagnostic oneRoom with real token renewal; not 1000gate',outdir=str(out))),flush=True)
with (out/'run.log').open('w') as f:
 try:rc=subprocess.run(cmd,cwd=root,stdout=f,stderr=subprocess.STDOUT,timeout=180).returncode
 except subprocess.TimeoutExpired:rc=124
r=json.loads((out/'report.json').read_text()) if (out/'report.json').is_file() else {}
e=dict(diagnostic_only=True,exit=rc,seconds=time.monotonic()-start,passed=bool(rc==0 and r.get('passed') and r.get('in_room_renewal_verified')),rooms=r.get('unique_room_count'),latency=r.get('latency'),renewals=r.get('token_renewal_count'),failure=r.get('invariant'),error=r.get('error'),locations=r.get('failure_locations'))
(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n');print(json.dumps(e,indent=2),flush=True)
print((out/'run.log').read_text()[-2200:],flush=True)
raise SystemExit(0 if e['passed'] else 1)
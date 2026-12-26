from pathlib import Path
import json,subprocess,time
root=Path.cwd();out=root/'.cache/day34-real'/('single-recovery-readiness-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
inv=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True))
cmd=next(t['command'] for t in inv['tests'] if t['name']=='PersistentGatewayJourney').copy()
i=next(i for i,x in enumerate(cmd) if x.endswith('/PersistentGatewayTest.py'))
cmd[i]=str(root/'.cache/day34-real/restart-renewal/single-recovery-readiness.py');cmd[cmd.index('--report')+1]=str(out/'report.json')
(out/'command.json').write_text(json.dumps(cmd,indent=2)+'\n');print(json.dumps(dict(starting='single actual unknown-ACK recovery diagnostic with observed Gateway-down fence only',output=str(out))),flush=True)
with (out/'run.log').open('w') as log:result=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=100)
print((out/'run.log').read_text()[-8000:]);print(str(out/'report.json'),flush=True)
raise SystemExit(result.returncode)
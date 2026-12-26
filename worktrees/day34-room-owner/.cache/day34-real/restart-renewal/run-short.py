from pathlib import Path
import json,subprocess,sys,time
r=Path.cwd();out=r/'.cache/day34-real/restart-renewal'/('short-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
inv=json.loads((r/'.cache/day34-real/normal-full-20261104-005209/inventory.json').read_text())
t=next(t for t in inv['tests'] if t['name']=='ServiceRestartAcceptance');cmd=t['command'].copy()
i=next(i for i,x in enumerate(cmd) if x.endswith('/ServiceRestartAcceptanceTest.py'))
cmd[i]=str(r/'.cache/day34-real/restart-renewal/short-six-process.py')
cmd[cmd.index('--report')+1]=str(out/'report.json')
# No battle-duration, total-deadline, credential lifetime, binary or database substitution.
(out/'command.json').write_text(json.dumps(cmd,indent=2)+'\n')
print(json.dumps(dict(starting='short real six-process TOKEN diagnostic only',output=str(out))),flush=True)
with (out/'run.log').open('w') as log:
 p=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=80)
print((out/'run.log').read_text()[-10000:]);print(str(out/'report.json'),flush=True)
raise SystemExit(p.returncode)
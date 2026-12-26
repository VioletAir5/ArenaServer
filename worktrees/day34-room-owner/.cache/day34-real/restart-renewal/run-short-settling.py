from pathlib import Path
import json,subprocess,sys,time
root=Path.cwd();mode=sys.argv[1];out=root/'.cache/day34-real/restart-renewal'/('settling-'+mode+'-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
inv=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True))
cmd=next(t['command'] for t in inv['tests'] if t['name']=='ServiceRestartAcceptance').copy()
i=next(i for i,x in enumerate(cmd) if x.endswith('/ServiceRestartAcceptanceTest.py'))
cmd[i]=str(root/'.cache/day34-real/restart-renewal/short-settling.py')
cmd[cmd.index('--report')+1]=str(out/'report.json');cmd.extend(['--battle-ticks','80','--expected-phase4',mode])
(out/'command.json').write_text(json.dumps(cmd,indent=2)+'\n')
print(json.dumps(dict(starting='short real PostgreSQL boundary diagnostic only',mode=mode,output=str(out))),flush=True)
with (out/'run.log').open('w') as log:r=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=80)
print((out/'run.log').read_text()[-6000:]);print(str(out/'report.json'),flush=True)
raise SystemExit(r.returncode)
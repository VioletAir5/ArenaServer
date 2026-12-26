from pathlib import Path
import json,subprocess,sys
n=Path(__file__).resolve().parent
c=n.parents[2]/'day35-room-fairness'
d=c/'.cache/day35-first-real-public-profile'
subprocess.run([sys.executable,'-B',str(n/'materialize-formal.py')],check=True)
a=json.loads((d/'active-materialization.json').read_text())
proc=subprocess.run([sys.executable,'-B',str(d/'run-actual-lobby-threads.py')])
e=Path(a['run'])/'evidence.json'
actual=json.loads(e.read_text())
if actual['status']=='controller_exited_requires_evidence_audit':
    subprocess.run([sys.executable,'-B',str(d/'audit-closed-dual-splice.py'),a['run'],a['root']],check=True)
else:
    raise RuntimeError('controller did not complete its ordinary closure audit')
print('controller rc',proc.returncode,'run',a['run'],flush=True)

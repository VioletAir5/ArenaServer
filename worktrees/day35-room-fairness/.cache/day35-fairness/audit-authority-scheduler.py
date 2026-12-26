from pathlib import Path
import json,subprocess,hashlib,xml.etree.ElementTree as ET
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
run=root/'.cache/day35-fairness/authority-scheduler-green-20261104-174843'
e=json.loads((run/'evidence.json').read_text())
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
tree=ET.parse(run/'tests.xml')
rows=[]
for t in tree.getroot().findall('.//testcase'):
 if any(x in t.attrib['name'] for x in ['OneManualRound','RealSteadyDue','FrozenManualTarget','StopDrains']):
  rows.append(dict(name=t.attrib['name'],time=t.attrib['time'],properties={p.attrib['name']:p.attrib['value'] for p in t.findall('./properties/property')}))
names=list(e['source_hashes_after'])
current={n:sha(root/n) for n in names}
assert current==e['source_hashes_after']
diff=subprocess.run(['git','diff','--check'],cwd=root,text=True,capture_output=True)
assert diff.returncode==0,diff.stdout+diff.stderr
(run/'final-diff.patch').write_bytes(subprocess.check_output(['git','diff','--']+names,cwd=root))
result=dict(head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),source_hashes=current,focused_tests=len(e['tests']),all_pass=e['green'],diff_check_pass=True,metrics=rows)
(run/'final-manifest.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,indent=2))

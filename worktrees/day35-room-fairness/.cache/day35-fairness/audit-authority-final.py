from pathlib import Path
import json,subprocess,hashlib,xml.etree.ElementTree as ET
root=Path.cwd();run=root/'.cache/day35-fairness/authority-continuation-green-20261104-175656'
e=json.loads((run/'evidence.json').read_text());sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest();tree=ET.parse(run/'tests.xml')
tests=[dict(name=t.attrib['name'],time=t.attrib['time'],failed=t.find('failure') is not None,skipped=t.find('skipped') is not None,properties={p.attrib['name']:p.attrib['value'] for p in t.findall('./properties/property')}) for t in tree.getroot().findall('.//testcase')]
names=list(e['source_hashes_after']);current={n:sha(root/n) for n in names};assert current==e['source_hashes_after']
check=subprocess.run(['git','diff','--check'],capture_output=True,text=True);assert check.returncode==0,check.stdout+check.stderr
(run/'final-diff.patch').write_bytes(subprocess.check_output(['git','diff','--']+names))
summary=dict(head=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),source_hashes=current,binary_sha256=e['binary_sha256'],authority_library_sha256=e['authority_library_sha256'],focused_tests=len(tests),failed=[t['name'] for t in tests if t['failed'] or t['skipped']],diff_check_pass=True,tests=tests)
(run/'final-manifest.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps({k:v for k,v in summary.items() if k!='tests'},indent=2))
for t in tests:
 if t['properties']:print(json.dumps(t,indent=2))
print(subprocess.check_output(['git','diff','--stat','--']+names,text=True))

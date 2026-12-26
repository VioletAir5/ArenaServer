from pathlib import Path
import hashlib,difflib,json
root=Path.cwd();out=root/'.cache/day35-fairness/registry-validation-proposal';m=json.loads((out/'manifest.json').read_text());patch=[]
for name,prior in m['before_sha256'].items():
 actual=hashlib.sha256((root/name).read_bytes()).hexdigest();assert actual==prior,name
 a=(root/name).read_text();b=(out/name).read_text();patch.extend(difflib.unified_diff(a.splitlines(True),b.splitlines(True),fromfile='a/'+name,tofile='b/'+name));m['after_sha256'][name]=hashlib.sha256((out/name).read_bytes()).hexdigest()
(out/'proposal.patch').write_text(''.join(patch));(out/'manifest.json').write_text(json.dumps(m,indent=2)+'\n');print('formatted proposal refreshed; source still unchanged')
from pathlib import Path
import hashlib,json
root=Path.cwd();out=root/'.cache/day35-fairness/registry-validation-proposal';m=json.loads((out/'manifest.json').read_text())
for name,expected in m['before_sha256'].items():
 actual=hashlib.sha256((root/name).read_bytes()).hexdigest()
 assert actual==expected,'concurrent change: '+name
for name in m['before_sha256']:
 data=(out/name).read_bytes();assert hashlib.sha256(data).hexdigest()==m['after_sha256'][name]
 (root/name).write_bytes(data)
m['status']='applied after root release and exact per-file SHA checks; not compiled or tested';(out/'manifest.json').write_text(json.dumps(m,indent=2)+'\n');print('applied5files; no git operations')
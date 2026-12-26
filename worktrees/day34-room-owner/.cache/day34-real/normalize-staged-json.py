from pathlib import Path
import json,subprocess,re,hashlib
r=subprocess.run(['git','diff','--cached','--check'],text=True,capture_output=True);Path('.cache/day34-real/final-whitespace-before.log').write_text(r.stdout+r.stderr)
paths=set(re.findall(r'^(.+?):\d+: trailing whitespace\.$',r.stdout,re.M));assert paths=={'services/room/contract.json'},paths
p=Path('services/room/contract.json');old=p.read_bytes();new=old.replace(b'\r\n',b'\n');assert old!=new and json.loads(old)==json.loads(new)
p.write_bytes(new)
Path('.cache/day34-real/final-json-eol-audit.json').write_text(json.dumps(dict(path=str(p),change='CRLF to LF only',json_semantics_unchanged=True,before_sha256=hashlib.sha256(old).hexdigest(),after_sha256=hashlib.sha256(new).hexdigest(),full_acceptance='.cache/day34-real/normal-full-20261104-133258/evidence.json'),indent=2)+'\n')
subprocess.run(['git','add',str(p)],check=True);subprocess.run(['git','diff','--cached','--check'],check=True)
print('Staged whitespace check clean; only new Room contract JSON line endings normalized, parsed JSON unchanged.')

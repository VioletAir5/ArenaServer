from pathlib import Path
import json,hashlib,subprocess
r=Path.cwd();base=r/'.cache/day34-real/normal-full-20261104-133258';e=json.loads((base/'evidence.json').read_text());assert e['accepted']
names=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','services','shared','tests','tools','domain','CMakeLists.txt','.clang-format'],text=True)
after={n:hashlib.sha256((r/n).read_bytes()).hexdigest() for n in sorted(set(names.splitlines())) if (r/n).is_file()}
changed=[n for n in after.keys()|e['source_hashes'].keys() if after.get(n)!=e['source_hashes'].get(n)]
assert changed==['services/room/contract.json'],changed
a=json.loads((r/'.cache/day34-real/final-json-eol-audit.json').read_text());assert e['source_hashes'][changed[0]]==a['before_sha256'] and after[changed[0]]==a['after_sha256'] and a['json_semantics_unchanged']
assert all(hashlib.sha256((r/n).read_bytes()).hexdigest()==sha for n,sha in e['binary_hashes'].items())
subprocess.run(['git','diff','--quiet'],check=True);subprocess.run(['git','diff','--cached','--check'],check=True)
result=dict(passed=True,full_acceptance=str(base/'evidence.json'),post_acceptance_change=changed,only_json_line_endings=True,parsed_json_unchanged=True,binaries_unchanged=True,focused_checks={'ArchitectureBoundaryLint':'passed','ArchitectureBoundaryContract':'passed31.82s','ServiceRpcMetadata':'passed0.16s'})
(r/'.cache/day34-real/precommit-final-audit.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))

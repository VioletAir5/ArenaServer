from pathlib import Path
import json,hashlib
root=Path(__file__).resolve().parents[3]
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
changed=['services/lobby/include/lobby/RoomDirectory.h','services/lobby/include/lobby/RoomMigration.h','services/lobby/src/RoomDirectory.cpp','services/lobby/src/RoomMigration.cpp']
out=root/'.cache/archive-manifest/cow-input'
for p in changed:
 f=out/p;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes((root/p).read_bytes())
base=json.loads((root/'.cache/archive-manifest/normal-20261104-223448-green/final-summary.json').read_text())
for p,v in base['owned_source_sha'].items():
 if p not in changed:assert sha(root/p)==v,(p,'unexpected change')
manifest={'scope':'Only immutable archive head map COW and requested API lifetime comments; public ABI/namespace/validation/m_rooms unchanged','changed_before_build':{p:sha(root/p) for p in changed},'expected_full_groups':base['groups'],'prior70':str(root/'.cache/archive-manifest/normal-20261104-223448-green'),'actual_cpp_expected_in_verbose':['services/lobby/src/RoomDirectory.cpp','services/lobby/src/RoomMigration.cpp'],'tests_unchanged':True}
(out/'source-input.json').write_text(json.dumps(manifest,indent=2));print(json.dumps(manifest,indent=2))
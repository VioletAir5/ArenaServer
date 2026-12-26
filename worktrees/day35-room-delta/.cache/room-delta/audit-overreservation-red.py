from pathlib import Path
import json,hashlib,xml.etree.ElementTree as ET
out=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-delta/.cache/room-delta/overreservation-red-20261105-205606')
e=json.loads((out/'evidence.json').read_text());case=ET.parse(out/'focused.xml').getroot().findall('.//testcase');assert len(case)==1
c=case[0];text=c.findtext('system-out','');assert c.find('failure') is not None and c.find('skipped') is None
assert 'RoomCoordinatorTest.cpp:857: Failure' in text and 'Value of: s.until(' in text
assert 'fixture transaction failed' not in text and 'retainedLowerBound' not in text
assert 'room_id=8 incarnation=2 tick=2' in text and 'room_id=7 incarnation=1 tick=3' not in text
assert e['source_stable'] and e['artifacts_stable']
assert all(x['pid_gone'] for x in e['commands'])
rows=json.loads((out/'compiled-scope-audit.json').read_text())['translation_units']
assert set(e['expected_changed_tus']).issubset({x['source'] for x in rows})
a={'classification':'ACTUAL SENSITIVE PUBLIC-PATH OVERRESERVATION RED','original_runner_classification_retained':e['stage'],'runner_bug':'CTest stores test output in testcase/system-out; failure element contains only Failed. Original runner inspected failure text only.','xml_sha256':hashlib.sha256((out/'focused.xml').read_bytes()).hexdigest(),'case':c.attrib,'assertion':'all canonical ACK wait at 857, after successful fixture and >codec retained lower-bound assertion','ordinary_room_evidence':'real canonical room8 tick2 logged','large_room_evidence':'room7 setup physical tick2 only; no canonical tick3 before 4s predicate ended','no_fixture_or_tool_failure':True,'source_stable':True,'artifacts_stable':True,'owned_children_terminal':True,'fresh_actual_compiler_mappings':len(rows),'changed_cpp_count':len(e['expected_changed_tus']),'limitation':'No counters injected; repeated rejection causal branch is source traced, not a measured per-attempt rejection count.'}
(out/'classification-audit.json').write_text(json.dumps(a,indent=2)+'\n');print(json.dumps(a,indent=2))
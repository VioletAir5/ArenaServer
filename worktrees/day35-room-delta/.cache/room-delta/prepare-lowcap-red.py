from pathlib import Path
import json,hashlib,subprocess,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-delta');cache=root/'.cache/room-delta';green=cache/'green'
p=green/'tests/lobby/RoomCoordinatorTest.cpp';s=p.read_text().replace('[large, group](auto& work, auto complete)','[large, group, responseBytes](auto& work, auto complete)').replace('exerciseRetainedReceiptReservation(32 * 1024, 1, 350);','exerciseRetainedReceiptReservation(32 * 1024, 1, 384);');p.write_text(s)
p.write_bytes(subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(root/p.relative_to(green))],input=p.read_bytes(),capture_output=True,check=True).stdout)
manifest=json.loads((cache/'green-manifest.json').read_text());manifest['files']['tests/lobby/RoomCoordinatorTest.cpp']['green_sha256']=hashlib.sha256(p.read_bytes()).hexdigest();(cache/'green-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
r=json.loads((cache/'green-review.json').read_text());r['new_tests']=[s.replace('64x350B','64x384B') for s in r['new_tests']];(cache/'green-review.json').write_text(json.dumps(r,indent=2)+'\n')
s=(cache/'run-overreservation-red.py').read_text();s=s.replace("['--run-red']","['--run-lowcap-red']").replace('Only --run-red','Only --run-lowcap-red').replace("('overreservation-red-'+","('configured-limit-red-'+")
a=s.index(" e['original_red_source']=");b=s.index(" e['withdrawn_fallback']=old;",a)
s=s[:a]+''' prior=cache/'overreservation-red-20261105-205606';original=json.loads((prior/'evidence.json').read_text());classification=json.loads((prior/'classification-audit.json').read_text())
 assert classification['no_fixture_or_tool_failure'] and classification['source_stable'] and classification['artifacts_stable']
 e['original_red_source']={p:sha(root/p) for p in owned}
 assert e['original_red_source']==original['source_before'],'Source moved since first RED'
 (out/'base.tar').write_bytes(subprocess.check_output(['git','archive',base]));(out/'prior-sensitive-red.json').write_text(json.dumps(classification,indent=2)+'\\n')
 for name,candidate in [('services/lobby/src/RoomCoordinator.cpp',cache/'codec-only-co.cpp'),('tests/lobby/RoomCoordinatorTest.cpp',green/'tests/lobby/RoomCoordinatorTest.cpp')]:
  (root/name).write_bytes(candidate.read_bytes());os.utime(root/name,None)
 e['red_semantics']='Prior fixed 4MiB-only fallback; Authority actual-config getter not yet applied; new configured32KiB case'
''' +s[b:].replace(" e['withdrawn_fallback']=old;", " ", 1)
s=s.replace('RoomCoordinator.RetainedReceiptReservationFallsBackWithoutStarvingCanonicalApply','RoomCoordinator.ConfiguredRecordBudgetFallsBackWithoutStarvingCanonicalApply')
s=s.replace("failure=cases[0].find('failure');text='' if failure is None else failure.attrib.get('message','')+'\\n'+(failure.text or '')","failure=cases[0].find('failure');text=cases[0].findtext('system-out','')")
s=s.replace("e['product_red']=bool(rc and failure is not None and 's.until(' in text and 'fixture transaction failed' not in text and 'retainedLowerBound' not in text)","e['product_red']=bool(rc and failure is not None and 'Value of: s.until(' in text and 'fixture transaction failed' not in text and 'retainedLowerBound' not in text and 'room_id=8 incarnation=2 tick=2' in text and 'room_id=7 incarnation=1 tick=3' not in text)")
(cache/'run-configured-limit-red.py').write_text(s)
print('prepared actual second RED runner, response384B ensures retained lower bound crosses configured32KiB; production limits unchanged')
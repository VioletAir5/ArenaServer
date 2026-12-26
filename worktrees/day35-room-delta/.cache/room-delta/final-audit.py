from pathlib import Path
import json,hashlib,subprocess,collections,xml.etree.ElementTree as ET,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-delta');cache=root/'.cache/room-delta';green=cache/'green';run=cache/'green-20261105-211109'
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
e=json.loads((run/'evidence.json').read_text());assert e['product_green'] and e['source_stable'] and e['artifacts_stable'] and e['cases']==80
manifest=json.loads((cache/'green-manifest.json').read_text());owned=list(manifest['files'])
assert all(sha(root/p)==manifest['files'][p]['green_sha256']==sha(green/p) for p in owned)
check=subprocess.run(['git','diff','--check'],cwd=root,capture_output=True,text=True);assert check.returncode==0,check.stdout+check.stderr
changes=subprocess.check_output(['git','diff','--name-only'],cwd=root,text=True).splitlines();assert set(changes)==set(owned),changes
original=cache/'overreservation-red-20261105-205606/original-red';patch=[]
for p in owned:
 assert sha(original/p)==manifest['files'][p]['red_sha256'],p
 patch.extend(difflib.unified_diff((original/p).read_text().splitlines(keepends=True),(green/p).read_text().splitlines(keepends=True),fromfile='a/'+p,tofile='b/'+p))
(cache/'green.patch').write_text(''.join(patch));(cache/'final-source.patch').write_bytes(subprocess.check_output(['git','diff','--binary'],cwd=root))
compiled=json.loads((run/'compiled-scope-audit.json').read_text());maps=compiled['translation_units'];assert len(maps)==51
for m in maps:
 assert sha(m['object'])==m['object_sha256'] and sha(m['source'])==m['source_sha256']
 assert all(sha(p)==h for p,h in m['headers'].items())
cases=ET.parse(run/'focused.xml').getroot().findall('.//testcase');groups={p:len([t for t in cases if t.attrib['name'].startswith(p)]) for p in ['AtomicJournalTest.','LobbyAuthorityTest.','RoomCoordinator.']}
interesting={t.attrib['name']:t.attrib.get('time') for t in cases if any(k in t.attrib['name'] for k in ['RetainedReceiptReservation','ConfiguredRecordBudget','RoomOnlyNoop','RoomOnlyPrune','OneManualRound','RealSteadyDueDebt','InvalidContinuationJob'])}
anchors={}
for p,terms in {'services/lobby/include/lobby/LobbyAuthority.h':['class Snapshot','struct Snapshot','roomBudgetLimits','submitRooms'], 'services/lobby/src/LobbyAuthority.cpp':['canUseRoomOnly','freezeRooms(','verifiesTransition(','LobbyAuthority::roomBudgetLimits','LobbyAuthority::submitRooms('], 'services/lobby/src/RoomCoordinator.cpp':['applyBudget(','const auto limits = authority.roomBudgetLimits();','reservedBytes <= limits.bytes'], 'shared/src/persistence/AtomicJournal.cpp':['Snapshot::verifiesTransition(']}.items():
 lines=(root/p).read_text().splitlines();anchors[p]={term:[i+1 for i,l in enumerate(lines) if term in l] for term in terms}
summary={'status':'80/80 normal focused GREEN; no performance or SAN acceptance claim','head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'branch':subprocess.check_output(['git','branch','--show-current'],cwd=root,text=True).strip(),'worktree':str(root),'owned_files':{p:sha(root/p) for p in owned},'first_red':str(cache/'overreservation-red-20261105-205606/classification-audit.json'),'first_red_original_parser_failure_retained':True,'second_red':str(cache/'configured-limit-red-20261105-210920/evidence.json'),'green':str(run/'evidence.json'),'registered_groups':groups,'interesting_case_seconds':interesting,'actual_fresh_green_tus':len(compiled['this_build_compiles']),'verified_total_actual_mapping_objects':len(maps),'static_diff_check':'PASS','source_equals_candidate':True,'only_owned8_files_changed':True,'all_owned_children_terminal':all(x['pid_gone'] for x in e['commands']),'anchors':anchors,'graph':'pending; source uncommitted; root owns last valid graph/strict parser failure','limitations':['No formal100k+1000/60s SLO, P99, fullSAN or throughput claim','Archive Store/controller wiring remains later integration','whole-write proof uses existing bounded writes and actual private provenance, no Journal data-structure redesign','Producer reservation covers known payload values only, no generic callback capture introspection']}
(cache/'final-review.json').write_text(json.dumps(summary,indent=2)+'\n')
review=json.loads((cache/'green-review.json').read_text());review['status']='ACTUAL80/80NORMALFOCUSEDGREEN; ROOT REVIEW, UNCOMMITTED';review['source_red_still_frozen']=False;review['source_fixed_green_frozen']=True;review['verification']=summary['green'];review['known_limits']=[x for x in review['known_limits'] if 'Not compiled/tested yet' not in x and 'prepared only' not in x];(cache/'green-review.json').write_text(json.dumps(review,indent=2)+'\n')
print(json.dumps({k:summary[k] for k in ['status','registered_groups','interesting_case_seconds','actual_fresh_green_tus','verified_total_actual_mapping_objects','static_diff_check','source_equals_candidate','only_owned8_files_changed','all_owned_children_terminal','anchors']},indent=2))
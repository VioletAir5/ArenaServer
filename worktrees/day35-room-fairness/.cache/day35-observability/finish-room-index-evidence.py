from pathlib import Path
import json,hashlib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
base=root/'.cache/day35-observability/co-running-index'
run=base/'allocation-native-20261106-021638'
e=json.loads((run/'evidence.json').read_text())
p=base/'run-allocation-harness.py'
s=p.read_text()
assert s.count('linkcwd=linkpath.parent.parent')==1
p.write_text(s.replace('linkcwd=linkpath.parent.parent','linkcwd=linkpath.parent.parent.parent'))
correction={
'original_evidence_preserved':str(run/'evidence.json'),
'tool_gap':'Standalone runner resolved unused original relative linkinputs from CMakeFiles rather than tests/lobby. Therefore normal_artifacts_before contains only resolved absolute original DSOs; it is NOT a full unused product.o/.a stability proof.',
'executed_link_valid':'Actual standalone link only used absolute fresh candidate.o/output and normal flags; no relative product/GTest archives or libraries retained. Its actual cwd does not affect this compilation/link or .d/header/ELF/DSO proof.',
'actual_harness_proof':{'actual_compile_exit':next(c['exit'] for c in e['commands'] if c['label']=='compile'),
'actual_link_exit':next(c['exit'] for c in e['commands'] if c['label']=='link'),
'actual_run_exit':next(c['exit'] for c in e['commands'] if c['label']=='run'),
'passed':e['cases_passed'],'source_header_stable':e['source_stable'],
'header_in_actual_d':str(root/'services/lobby/src/RoomJobIndex.h') in e['actual_dependencies_after_compile'],
'object_elf_stable':e['ELF_object_stable'],'actual_DSO_stable':e['DSO_stable'],
'no_UBSan_diagnostic':e['no_UBSan_diagnostic'],'forced_cleanup':e['forced_cleanup']},
'future_script_corrected':True,'future_script_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),
'no_native_rerun':'None; correction only unusedartifact audit scope, not candidate/runtime behavior.',
'normal_product_closure':'Use integration_audit normal24 evidence separately, not this standalone to claim full product build mapping.'}
(run/'unused-artifact-scope-correction.json').write_text(json.dumps(correction,indent=2)+'\n')
final={'status':'Root normal24GREEN + standalone5GREEN; source3files unchanged/uncommitted by child',
'source_manifest':str(base/'source-manifest.json'),
'normal24':'Root integration_audit coordinator-index-review/normal-20261105-181044 (24actualregistered/0fail/skip; child did not rerun)',
'standalone5':str(run/'evidence.json'),
'standalone_audit_scope_correction':str(run/'unused-artifact-scope-correction.json'),
'boundary':'Actual privatehelper fault/release plus analogous std::mapretrysequence. Not exact State.done callbackOOM injection; existing posteligible/preRPC exception loan gap explicitly outside Root authorizedslice.',
'graph':'Pending normal Root commit/clean source synchronization; preserve lastvalid graph if strictparser fails; child no graph-current claim.',
'no_commit_no_additional_native':True}
(base/'final-summary.json').write_text(json.dumps(final,indent=2)+'\n')
print(json.dumps({'actual_standalone':correction['actual_harness_proof'],'final_summary':str(base/'final-summary.json'),'correction':str(run/'unused-artifact-scope-correction.json')},indent=2))

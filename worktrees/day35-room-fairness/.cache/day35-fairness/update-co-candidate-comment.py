from pathlib import Path
import json,hashlib,difflib,subprocess
root=Path.cwd();out=root/'.cache/day35-fairness/coalesced-pass-proposal'
original=(out/'RoomCoordinator.original.cpp').read_text();candidate=(out/'RoomCoordinator.candidate.cpp').read_text()
old='''            // Physical completion already released its loans. Preserve
            // the old owner-local drain if posting cannot allocate.'''
new='''            // Owner completions may have queued actions; preserve
            // synchronous drain if posting cannot allocate.'''
assert candidate.count(old)==1;candidate=candidate.replace(old,new)
candidate=subprocess.check_output(['clang-format','-style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(root/'services/lobby/src/RoomCoordinator.cpp')],input=candidate.encode()).decode()
(out/'RoomCoordinator.candidate.cpp').write_text(candidate)
(out/'candidate.patch').write_text(''.join(difflib.unified_diff(original.splitlines(True),candidate.splitlines(True),fromfile='a/services/lobby/src/RoomCoordinator.cpp',tofile='b/services/lobby/src/RoomCoordinator.cpp')))
manifest=json.loads((out/'manifest.json').read_text());manifest['candidate_sha256']=hashlib.sha256(candidate.encode()).hexdigest();manifest['baseline_component_commit']='3ace7e994c8b23d8d22314165ac4615ddee9283e'
manifest['causal_red_plan']={'seam':'Root separately authorizes ordinary single-IO1000-room current3ace BEFORE, applies only candidateCo, runs96+3smoke, then same ordinary AFTER.','configuration':'Identical original45s warmup; all1000 real first ticks and physical drain required before original2s40000-due count. No pass-counter/blocked-owner or IO-thread-model changes.','boundary':'Warmup/applied/rejected/epochChurn and all-due counts are component diagnostic outcomes, not full10s+60s hot100k/1000 or P99 acceptance.'}
(out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps(dict(original=manifest['original_sha256'],candidate=manifest['candidate_sha256'],baseline=manifest['baseline_component_commit'],not_applied=True),indent=2))

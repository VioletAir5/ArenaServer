from pathlib import Path
import ast,hashlib,json,subprocess
c=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observability/receipt-visit-causal');root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
runner=c/'run-once.py';ast.parse(runner.read_text());plan=json.loads((c/'plan.json').read_text());plan['runner']={'path':str(runner),'sha':sha(runner),'syntax':'ast.parse only, no runner/native execution','invocation':['python3',str(runner),'--execute','--parent-evidence',plan['parent_evidence']]};(c/'plan.json').write_text(json.dumps(plan,indent=2)+'\n')
en=(c/'RoomCoordinator.enabled.cpp').read_text();ref=(c/'RoomCoordinator.reference.cpp').read_text();assert en.replace('const bool reusable = cached &&','const bool reusable = false && cached &&',1)==ref
for name,want in plan['source_guards'].items():assert sha(root/name)==want
assert (c/'test-instrumentation.diff').read_text().count('@@')==6
print(json.dumps({'status':'CACHE_ONLY_STATIC_SYNTAX_AND_STRICT_DIFF_OK_NO_NATIVE','plan_sha':sha(c/'plan.json'),'runner_sha':sha(runner),'source_guards':plan['source_guards'],'diff_lines':{p.name:len(p.read_text().splitlines()) for p in c.glob('*.diff')}},indent=2))
print('CO_INSTRUMENTATION\n'+(c/'co-instrumentation.diff').read_text());print('TEST_INSTRUMENTATION\n'+(c/'test-instrumentation.diff').read_text());print('REFERENCE_ONLY\n'+(c/'reference-only.diff').read_text())
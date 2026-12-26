from pathlib import Path
import json,hashlib,subprocess,ast
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/collector-real-bridge'
p=out/'collector-real-bridge.cpp'
s=p.read_text()
anchor='''        requireHealthy(observer);
        std::cout << "COHORT_CAPTURE expected="'''
assert s.count(anchor)==1
s=s.replace(anchor,'''        if (Mono::now() > tailGuard)
            throw std::runtime_error("cohort completed beyond original tail guard");
        requireHealthy(observer);
        std::cout << "COHORT_CAPTURE expected="''',1)
anchor='''              << " sample_count=" << observer.histogram.sampleCount'''
# clang may have separated streaming indentation; locate exact source first below.
if anchor in s:
    s=s.replace(anchor,'''              << " auto_due=" << finalAuthority.autoDue
              << " auto_admitted=" << finalAuthority.autoAdmitted
              << " pending_auto_debt=" << finalAuthority.pendingAutoDebt
'''+anchor,1)
formatted=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
'--assume-filename='+str(root/'tests/lobby/collector-real-bridge.cpp')],input=s,text=True,capture_output=True,check=True).stdout
p.write_text(formatted)
script=out/'bridge.py'
s=script.read_text().replace("def stable():\n",'''def stable():
 assert not os.environ.get("LD_PRELOAD"),"bridge must not replace clocks/libraries"
''',1)
ast.parse(s)
script.write_text(s)
plan=json.loads((out/'plan.json').read_text())
plan['bridge_sha256']=hashlib.sha256(p.read_bytes()).hexdigest()
plan['script']=str(script)
plan['script_sha256']=hashlib.sha256(script.read_bytes()).hexdigest()
plan['script_syntax']='AST PASS; --build/--run never invoked'
plan['guard_notes']='Tail deadline checked both before each IO turn and after complete; physicalclose is separate from any postT1 logicaldebt. Runner rejects LD_PRELOAD. No rawclock10ms sampler added to this minimum plumbing candidate.'
plan['actual_source_sha256']={q:hashlib.sha256((root/q).read_bytes()).hexdigest() for q in [
'services/lobby/include/lobby/LobbyAuthority.h','services/lobby/src/LobbyAuthority.cpp',
'services/lobby/src/RoomCoordinator.cpp','services/lobby/src/RoomJobIndex.h',
'services/lobby/include/lobby/AckLatencyHistogram.h']}
(out/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'bridgeSHA':plan['bridge_sha256'],'runnerSHA':plan['script_sha256'],
'planSHA':hashlib.sha256((out/'plan.json').read_bytes()).hexdigest(),
'noNative':True,'manualRequestCalls':formatted.count('requestTick'),
'debtStatsPrinted':'pending_auto_debt=' in formatted},indent=2))

from pathlib import Path
import subprocess,time,json
root=Path.cwd(); out=root/'.cache/orphan-stage-audit';start=time.monotonic()
p=subprocess.run([str(root/'build/tests/lobby/arena_lobby_room_coordinator_tests'),'--gtest_filter=RoomCoordinator.RetiredHistoryIdleDiagnosticKeepsExactHintsBounded','--gtest_output=xml:'+str(out/'idle-recheck.xml')],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=30)
(out/'idle-recheck.log').write_text(p.stdout);r=dict(exit_code=p.returncode,seconds=time.monotonic()-start,output=p.stdout);(out/'idle-recheck.json').write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r))
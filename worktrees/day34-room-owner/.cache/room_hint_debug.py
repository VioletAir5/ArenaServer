import subprocess
from pathlib import Path
cmd=['gdb','--batch','-ex','catch throw','-ex','run','-ex','bt 12','--args','build/tests/lobby/arena_lobby_room_coordinator_tests','--gtest_filter=RoomCoordinator.RetiredHistoryIdleDiagnosticKeepsExactHintsBounded']
r=subprocess.run(cmd,capture_output=True,text=True,timeout=30);Path('.cache/room-hint-memo/baseline-gdb.log').write_text(r.stdout+r.stderr);print((r.stdout+r.stderr)[-7000:])
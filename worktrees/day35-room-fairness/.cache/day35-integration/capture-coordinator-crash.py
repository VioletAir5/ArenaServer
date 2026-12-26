from pathlib import Path
import subprocess,time,json,hashlib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');out=root/'.cache/day35-integration'/time.strftime('coordinator-crash-%Y%m%d-%H%M%S');out.mkdir()
args=['gdb','-q','-batch','-ex','set pagination off','-ex','set print frame-arguments none','-ex','set disable-randomization off','-ex','handle SIGPIPE nostop noprint pass','-ex','run','-ex','thread apply all bt 24','--args',str(root/'build/tests/lobby/arena_lobby_room_coordinator_tests'),'--gtest_filter=RoomCoordinator.LostSourceCreatesNewDurableEpochOnHealthySibling','--gtest_repeat=80']
t=time.monotonic()
with (out/'gdb.log').open('w') as log:
 p=subprocess.Popen(args,cwd=root,stdout=log,stderr=subprocess.STDOUT)
 print(json.dumps({'pid':p.pid,'out':str(out)}),flush=True)
 try:rc=p.wait(timeout=90)
 except subprocess.TimeoutExpired:p.terminate();p.wait(timeout=10);rc=124
(out/'evidence.json').write_text(json.dumps({'argv':args,'rc':rc,'seconds':time.monotonic()-t,'scope':'owned debugger inferior; no product/test changes; inspect SIGSEGV rather than treating tool exit0 as PASS'},indent=2)+'\n')
print((out/'gdb.log').read_text()[-15000:])
import subprocess
from pathlib import Path
base=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-worker/red-fair-20261104-165501')
with (base/'throw-stack.log').open('w') as f:
 subprocess.run(['gdb','-batch','-ex','set pagination off','-ex','catch throw','-ex','run --gtest_filter=RoomWorker.TimerSchedulingFailureCannotStrandAcceptedCpuLoan','-ex','bt','--args',str(base/'worker-tests')],stdout=f,stderr=subprocess.STDOUT,timeout=30)
print((base/'throw-stack.log').read_text()[-14000:])
from pathlib import Path
import subprocess
main=Path('/home/wzt/ArenaServer');root=main/'.cache/worktrees/day32-config'
command=[str(main/'.cache/storage-venv/bin/python'),str(root/'tests/shared/clock/RunWithClock.py'),'--clock-shim',str(main/'build/tests/shared/clock/libarena_test_clock.so'),'--',str(main/'.cache/storage-venv/bin/python'),str(main/'.cache/day32-storage-smoke.py')]
raise SystemExit(subprocess.run(command,cwd=root).returncode)
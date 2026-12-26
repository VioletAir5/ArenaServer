from pathlib import Path
import subprocess
main=Path('/home/wzt/ArenaServer');root=main/'.cache/worktrees/day32-config'
for path in ['shared/runtime/config.py','shared/runtime/health.py','shared/runtime/rpc.py','services/storage/server.py','tests/shared/runtime/ConfigTest.py']:
    compile((root/path).read_text(),path,'exec')
cmd=[str(main/'.cache/storage-venv/bin/python'),str(root/'tests/shared/runtime/ConfigTest.py'),'--repository-root',str(root),'--descriptor',str(root/'build/shared/generated/rpc.desc'),'--report',str(main/'.cache/day32-python-config-report.json')]
raise SystemExit(subprocess.run(cmd,cwd=root).returncode)
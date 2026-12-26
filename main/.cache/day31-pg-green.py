from pathlib import Path
import subprocess
root=Path('/home/wzt/ArenaServer')
command=[str(root/'.cache/storage-venv/bin/python'),str(root/'tests/storage/DeadlineCancellationTest.py'),'--repository-root',str(root),'--descriptor',str(root/'build/shared/generated/rpc.desc'),'--pg-bin',str(root/'.cache/postgresql14/root/usr/lib/postgresql/14/bin'),'--pg-share',str(root/'.cache/postgresql14/root/usr/share/postgresql/14'),'--report',str(root/'build/tests/storage/deadline-cancellation-report.json')]
with (root/'build/tests/storage/deadline-cancellation.log').open('w') as log:
    result=subprocess.run(command,cwd=root,stdout=log,stderr=subprocess.STDOUT,timeout=45)
print((root/'build/tests/storage/deadline-cancellation.log').read_text()[-6000:])
raise SystemExit(result.returncode)
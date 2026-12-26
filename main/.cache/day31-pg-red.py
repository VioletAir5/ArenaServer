from pathlib import Path
import subprocess
root=Path('/home/wzt/ArenaServer')
old=root/'.cache/day31-old-9d1'
for name in subprocess.check_output(['git','ls-tree','-r','--name-only','9d1a2f0','services/storage','shared/runtime'],cwd=root,text=True).splitlines():
    target=old/name
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(subprocess.check_output(['git','show','9d1a2f0:'+name],cwd=root))
command=[str(root/'.cache/storage-venv/bin/python'),str(root/'tests/storage/DeadlineCancellationTest.py'),'--repository-root',str(root),'--source-root',str(old),'--pg-bin',str(root/'.cache/postgresql14/root/usr/lib/postgresql/14/bin'),'--pg-share',str(root/'.cache/postgresql14/root/usr/share/postgresql/14'),'--report',str(root/'build/tests/storage/day31-deadline-old-red.json'),'--only','checkout_healthcheck_reply_blackhole']
with (root/'build/tests/storage/day31-deadline-old-red.log').open('w') as log:
    result=subprocess.run(command,cwd=root,stdout=log,stderr=subprocess.STDOUT,timeout=30)
print('OLD_SOURCE_EXIT',result.returncode)
print((root/'build/tests/storage/day31-deadline-old-red.log').read_text()[-4000:])
raise SystemExit(0 if result.returncode !=0 else 1)
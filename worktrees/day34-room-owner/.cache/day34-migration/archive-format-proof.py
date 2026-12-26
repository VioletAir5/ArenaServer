from pathlib import Path
import shutil, json, hashlib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/.cache/day34-migration')
archive=root/'pre-final-format';archive.mkdir(exist_ok=True)
paths=[root/'final-green.json',root/'build-final.log',*root.glob('*-final.log'),*root.glob('*-final.xml')]
for p in dict.fromkeys(paths): shutil.copy2(p,archive/p.name)
print('Archived',len(set(paths)),'actual proof/log/XML files; original manifest SHA256',hashlib.sha256((archive/'final-green.json').read_bytes()).hexdigest())
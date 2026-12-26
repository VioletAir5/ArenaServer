from pathlib import Path
root=Path.cwd();cache=root/'.cache/day35-fairness'
s=(cache/'audit-co-status-wal.py').read_text()
old="root=Path.cwd();run=root/'.cache/day35-fairness/current69-co-status-20261104-210139';path=run/'state/lobby/authority.wal'"
new="root=Path.cwd();import sys;run=Path(sys.argv[1]).resolve();assert run.is_relative_to(root/'.cache/day35-fairness');path=run/'state/lobby/authority.wal'"
assert s.count(old)==1
(cache/'audit-component-wal.py').write_text(s.replace(old,new))
for phase in ('before','after'):
 (cache/f'run-current3ace-{phase}.py').write_text("from pathlib import Path\nimport sys,runpy\nassert sys.argv[1:]==['--run'], 'Requires separate root authorization'\np=Path(__file__).with_name('run-current3ace-component.py')\nsys.argv=[str(p),'"+phase+"','--run']\nrunpy.run_path(str(p),run_name='__main__')\n")
print('Prepared separate BEFORE/AFTER entrypoints; neither mutates source or chains the other phase')

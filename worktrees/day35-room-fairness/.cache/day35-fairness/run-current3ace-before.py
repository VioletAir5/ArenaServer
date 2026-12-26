from pathlib import Path
import sys,runpy
assert sys.argv[1:]==['--run'], 'Requires separate root authorization'
p=Path(__file__).with_name('run-current3ace-component.py')
sys.argv=[str(p),'before','--run']
runpy.run_path(str(p),run_name='__main__')

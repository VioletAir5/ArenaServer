from pathlib import Path
p=Path('.cache/coordinator_tests.py');s=p.read_text().replace("'lanes-green-1'","'lanes-green-2'").replace("'worker-green-2'","'worker-green-3'");p.write_text(s)
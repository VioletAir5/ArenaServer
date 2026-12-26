from pathlib import Path
import shutil
root=Path.cwd().resolve();target=root/'.cache/day34-migration/fixture-pre-coordinator-stop';target.relative_to(root)
target.mkdir(exist_ok=True)
for name in ['fixture-python-proof.json','fixture-final-supervisor_unit.log','fixture-final-journal_parser_unit.log','fixture-final-fixture_environment_unit.log']:
 source=root/'.cache/day34-migration'/name
 if source.exists():shutil.copy2(source,target/name)
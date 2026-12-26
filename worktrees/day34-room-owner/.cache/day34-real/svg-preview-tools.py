from pathlib import Path
import importlib.util,shutil,json
root=Path.cwd();d=sorted((root/'.cache/day34-migration').glob('real-fault-matrix-*'))[-1]
print(json.dumps(dict(artifact=str(d/'phase-timeline.svg'),cairosvg=bool(importlib.util.find_spec('cairosvg')),rsvg=shutil.which('rsvg-convert'),inkscape=shutil.which('inkscape'),chromium=shutil.which('chromium'))),flush=True)
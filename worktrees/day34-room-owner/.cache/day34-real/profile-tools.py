from pathlib import Path
import json,shutil
print(json.dumps(dict(perf=shutil.which('perf'),gdb=shutil.which('gdb'),perf_paths=[str(p) for p in Path('/usr/lib').glob('linux-tools*/**/perf')],perf_paranoid=Path('/proc/sys/kernel/perf_event_paranoid').read_text().strip())),flush=True)
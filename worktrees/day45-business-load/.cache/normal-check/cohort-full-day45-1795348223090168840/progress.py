import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import time

parser = argparse.ArgumentParser()
parser.add_argument('run', type=Path)
args = parser.parse_args()
run = args.run.resolve()
client = run/'full/client'
plan = json.loads((client/'plan.json').read_text())
assert len(plan['plan']['arrivals']) == 10000
spec = plan['plan']['spec']
assert spec == {'seed':1927,'input_events':8,'rate':3,'max_run_seconds':30}
assert all(row['cohort'] == index and row['offset_ns'] == index * 2_000_000_000
           for index,row in enumerate(plan['plan']['arrivals']))
pids={}
expected=[b'--cohorts',b'10000',b'--period-ms',b'2000',b'--inflight',b'16']
for process in Path('/proc').iterdir():
    if not process.name.isdecimal():
        continue
    try:
        argv=(process/'cmdline').read_bytes().split(b'\0')
        target=str(run/'run.py').encode()
        relative=str((run/'run.py').relative_to(Path.cwd())).encode()
        if (target in argv or relative in argv) and b'full' in argv:
            name='harness'
        elif str(client).encode() in argv and any(x.endswith(b'/BusinessCohortLoad.py') for x in argv):
            for index in range(0,len(expected),2):
                assert argv[argv.index(expected[index])+1]==expected[index+1]
            name='client'
        else:
            continue
        stat=(process/'stat').read_text().rpartition(')')[2].split()
        if stat[0] != 'Z':
            pids[name]={'pid':int(process.name),'start_ticks':int(stat[19]),'status':stat[0]}
    except (FileNotFoundError,PermissionError,ProcessLookupError):
        continue
records=[]
path=client/'cohorts.jsonl'
if path.is_file():
    with path.open() as stream:
        for line in stream:
            if line.endswith('\n'):
                records.append(json.loads(line))
identities={row['cohort'] for row in records}
assert len(identities)==len(records)
physical=[folder for folder in client.iterdir() if folder.is_dir() and folder.name.isdecimal()]
for directory in physical:
    assert int(directory.name)<10000
summary=(client/'summary.json').is_file()
if not summary:
    assert set(pids)=={'client','harness'}
result={'state':'summary present' if summary else 'live',
        'observed_monotonic_ns':time.monotonic_ns(),'processes':pids,
        'source_commit':(run/'source-commit').read_text().strip(),
        'plan_sha256':plan['sha256'],'first_launch_target':0.5,
        'planned_admissions':10000,'active_or_terminal_directories':len(physical),
        'terminal_records_written':len(records),
        'states':dict(Counter(row['state'] for row in records)),
        'minimum_launch_window_s':20000,
        'plan_file':str(client/'plan.json'),'artifact_summary_present':summary}
print(json.dumps(result))

from pathlib import Path
from tempfile import TemporaryDirectory
import json, os, subprocess, time

normal=Path(".cache/normal")
origin=time.monotonic_ns()
payload=bytes(range(256))*8
pairs, single=[], []
with TemporaryDirectory(prefix="arena-durability-probe-") as path:
    mount=subprocess.check_output(["findmnt","-n","-o","FSTYPE,SOURCE","-T",path],text=True).split()
    fd=os.open(Path(path)/"control.wal",os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        for index in range(120):
            scheduled=origin+index*50_000_000
            remaining=scheduled-time.monotonic_ns()
            if remaining>0:
                time.sleep(remaining/1_000_000_000)
            durations=[]
            for _ in range(2):
                assert os.write(fd,payload)==len(payload)
                started=time.monotonic_ns()
                os.fdatasync(fd)
                durations.append(time.monotonic_ns()-started)
            single.extend(durations)
            pairs.append(sum(durations))
    finally:
        os.close(fd)
def describe(values):
    ordered=sorted(values)
    return {"samples":len(values),"p50_ns":ordered[(len(values)+1)//2-1],
            "p99_ns":ordered[(99*len(values)+99)//100-1],"over_10ms":sum(x>10_000_000 for x in values)}
result={"mount":mount,"scope":"Fresh private file, no Arena processes; 120 pairs, two 2048-byte appends and real fdatasync per 50 ms turn.",
        "single":describe(single),"paired":describe(pairs)}
path=normal/f"day38-local-fdatasync-control-{time.time_ns()}.json"
path.write_text(json.dumps(result,indent=2)+"\n")
print(path)
print(json.dumps(result))

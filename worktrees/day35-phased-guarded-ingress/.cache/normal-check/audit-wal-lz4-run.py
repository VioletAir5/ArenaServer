from pathlib import Path
import json, subprocess, concurrent.futures
n=Path(__file__).resolve().parent; pointer=n/"public-candidate.json"
p=json.loads(pointer.read_text()); run=Path(p["run"]); root=Path(p["root"])
e=json.loads((run/"evidence.json").read_text())
assert e["status"] not in ("running","starting") and not Path("/proc",str(e["controller_pid"]),"stat").exists(), e["status"]
def audit(pair):
    script,args=pair
    out=n/(script.removesuffix(".py")+"-wal-lz4.log")
    with out.open("w") as log:
        result=subprocess.run(["python3","-B",str(n/script),*map(str,args)],stdout=log,stderr=subprocess.STDOUT)
    print(script,result.returncode,out.read_text()[-1650:],flush=True)
    result.check_returncode()
checks = [("audit-formation-room-wal-lz4.py", (run, root)),
          ("audit-health-samples.py", (run,))]
if "normal_warm_status" in e["public_result"]:
    checks.append(("audit-monotonic-durable-ticks.py", (pointer,)))
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    list(pool.map(audit, checks))
for script,args in [
    ("decode-wal-lz4-measurement.py",()),
    ("finalize-wal-lz4.py",()),
]:
    audit((script,args))

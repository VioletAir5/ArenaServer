from pathlib import Path
import json, subprocess, concurrent.futures
n=Path(__file__).resolve().parent; pointer=n/"public-candidate.json"
p=json.loads(pointer.read_text()); run=Path(p["run"]); root=Path(p["root"])
e=json.loads((run/"evidence.json").read_text())
assert e["status"] not in ("running","starting") and not Path("/proc",str(e["controller_pid"]),"stat").exists(), e["status"]
def audit(pair):
    script,args=pair
    out=n/(script.removesuffix(".py")+"-heartbeat-batch.log")
    with out.open("w") as log:
        result=subprocess.run(["python3","-B",str(n/script),*map(str,args)],stdout=log,stderr=subprocess.STDOUT)
    print(script,result.returncode,out.read_text()[-1650:],flush=True)
    result.check_returncode()
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    list(pool.map(audit,[
       ("audit-formation-room-wal-splices.py",(run,root)),
       ("audit-health-samples.py",(run,)),
       ("audit-monotonic-durable-ticks.py",(pointer,)),
    ]))
for script,args in [
    ("decode-heartbeat-batch-measurement.py",()),
    ("finalize-heartbeat-batch.py",()),
    ("compare-heartbeat-batch-thread-cost.py",(n/"day35-i256-room-capacity-comparison.json",n/"day35-data-credit-preflight-comparison.json",n/"day35-data-credit-floor-comparison.json",n/"day35-post-revert-i256-comparison.json",n/"day35-readiness-query-comparison.json",n/"day35-room-wire-field-scratch-comparison.json",n/"day35-checkpoint-ownership-comparison.json",n/"day35-room-idle32-comparison.json",n/"day35-heartbeat-batch-comparison.json"))
]:
    audit((script,args))

import hashlib,json,os,platform,subprocess
from pathlib import Path
base=Path("build/chaos-20261011-v02-final")
summary=json.loads((base/"live.json").read_text())
paths=[Path(h["binary"]) for h in summary["hosts"]]
data={"tested_source_commit":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
"previous_user_commit":"d5cf131","kernel":platform.release(),"platform":platform.platform(),
"compiler":subprocess.check_output(["g++-15","--version"],text=True).splitlines()[0],
"python":platform.python_version(),"asan_options":"detect_leaks=1:halt_on_error=1:abort_on_error=1",
"ubsan_options":"halt_on_error=1:print_stacktrace=1",
"binary_sha256":{str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
"command":"python3 -B tests/gateway/net/ChaosRun.py --binary-dir build-asan/tests/gateway/net --duration 1800 --peak-connections 64 --seed 20261011 --output build/chaos-20261011-v02-final"}
(base/"manifest.json").write_text(json.dumps(data,indent=2)+"\n")
print(summary["status"],summary["workload_seconds"],summary["rounds"])
print(data["tested_source_commit"])

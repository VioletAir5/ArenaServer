from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import json
import subprocess
import sys
import tempfile

source = Path.cwd()
sys.dont_write_bytecode = True
sys.path.insert(0, str(source / "tests/load"))
import BusinessCapacityRun as runner
from BusinessBaseline import read, write_json
from BusinessCapacity import observations, validate_plan
from BusinessLoad import SECOND

slot = Path(__file__).resolve().parent
manifest = read(slot / "day50-runner-preflight/capacity-plan.json")["plan"]
_, spec, _ = validate_plan(manifest)
ledger = read(Path("/home/wzt/ArenaServer/.cache/64day-progress.json"))
old = ledger["day45_sustained_backlog_correlation"]["execution"]
for proc in old["state"]["processes"].values():
    info = Path(f"/proc/{proc['pid']}/stat")
    if info.exists():
        now = info.read_text().rsplit(") ", 1)[1].split()
        assert int(now[19]) != proc["start_ticks"] or now[0] == "Z", "original load still live"
closed = Path(old["source"]["path"]).parent / "ab-profiled/verification.json"
assert read(closed)["graceful"]

opts = read(Path(ledger["day46_business_baseline"]["live_manifest"]["path"]))["options"]
inputs = manifest["provenance"]
paths = inputs["target"]["binaries"]
out = Path(sys.argv[1])
out.mkdir(mode=0o700)
report = out / "fixture.json"
fixture_args = Namespace(repository_root=Path(opts["service_root"]),
    report=report, **{k: Path(opts[k]) for k in ("pg_bin", "pg_share", "pg_lib")},
    **{name: Path(paths[path]["path"]) for name, path in runner.base.BINARIES.items()})
with patch.object(subprocess.Popen, "kill", subprocess.Popen.terminate):
    stack = runner.MetricsFixture(fixture_args, Path(opts["clock_shim"]))
    stack.cluster.close = stack.stop_database
    try:
        stack.setup()
        with tempfile.TemporaryDirectory(dir=stack.cluster.root, prefix="capacity-smoke-accounts-") as tmp:
            phase = SimpleNamespace(name="smoke", cohorts=2, period_ms=2000)
            runner.seed_accounts(stack, Path(tmp), (phase,))
            runner.run_client(stack, out, Path(tmp) / "smoke.accounts.json", phase, spec,
                              inflight=4, sample_ms=500)
    finally:
        stack.close()
        write_json(report, stack.report)

assert stack.report["cluster_cleaned"] and not stack.report["forced_kills"]
assert len(stack.report["shutdowns"]) == 6
assert not stack.report.get("cleanup_errors") and not stack.report.get("service_cleanup_errors")
data = read(out / "smoke/summary.json")
assert data["states"] == {"passed": 2}, data["states"]
assert data["hdr"]["series"]["due-reply"]["count"] > 0
gauges = observations(out / "smoke/observations.jsonl", data["origin_ns"], data["admission_window_end_ns"], 3*SECOND)
assert all(role in gauges and gauges[role]["samples"] >= 3 for role in runner.ROLES)
assert all("queue_capacity" in gauges[role] for role in ("auth", "room-a", "room-b", "lobby"))
evidence = dict(scope="real two-cohort private Release smoke, below ten-minute staircase",
                source=inputs["target"]["server_commit"], clean_shutdowns=6,
                passed_cohorts=2, physical_requests=data["physical_samples"], services=gauges)
write_json(out / "verified.json", evidence)
print(json.dumps({"scope":evidence["scope"],"cohorts":data["states"],
                  "requests":evidence["physical_requests"],"clean_shutdowns":6,
                  "observations":{role:stats["samples"] for role,stats in gauges.items()}}))

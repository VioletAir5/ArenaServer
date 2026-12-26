"""Summarize a terminal Arena normal soak without changing its official verdict."""
from pathlib import Path
import argparse
import csv
import hashlib
import json
import math

parser = argparse.ArgumentParser()
parser.add_argument("report", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()
raw = args.report.read_bytes()
report = json.loads(raw)
records = list(csv.DictReader((args.report.parent/"matches.csv").open()))
slope = report.get("steady_percent_per_hour") or {}
game_count = report.get("completed_matches",0)
ack_family = "arena_tick_durable_ack_lag_seconds"
slo = report.get("slo") or {}
observed = [(role, metric, values) for role, metrics in slo.items() for metric, values in metrics.items()]
misses = [{"role":role, "metric":metric, **values}
          for role, metric, values in observed if not values["passed"]]
physical = Path("/home/wzt/ArenaServer/.cache/worktrees/day57-v09-soak/.cache/normal-check")
phase = json.loads((physical/"day57-wal-phase-diagnosis.json").read_text())
sample = json.loads((physical/"day57-idle-fdatasync.json").read_text())
only_eligible = [row for row in misses if row["role"]=="lobby" and row["metric"]==ack_family]
ordinary = {
    "two_hour_and_match_count": report.get("elapsed_seconds",0) >= 7200 and game_count >= 1000,
    "unique_durable_matches": game_count == len(records) == len({row["match"] for row in records})
        and game_count >= 1000,
    "recorded_traceable_business_errors": report.get("business_errors",0)*1000 < report.get("operations",0),
    "asset_reconciliation": report.get("season",{}).get("asset_difference") == 0
        and report.get("season",{}).get("match_outboxes") == game_count,
    "audit_exactly_once": report.get("audit_events") == game_count,
    "clean_exit": report.get("graceful_services") == 6 and report.get("redis_exit_code") == 0,
    "sanitizer_reports": report.get("sanitizer_diagnostics") == 0,
    "remaining_slo_families": {metric for _,metric,_ in observed} ==
        {ack_family, "arena_rpc_client_duration_seconds", "arena_rpc_server_duration_seconds"}
        and len(misses)==len(only_eligible),
    "steady_rss_and_fd": bool(slope) and all(math.isfinite(v) and v < 1 for role in slope.values() for v in role.values()),
    "no_functional_failure": report.get("functional_smoke_passed") is True and "error" not in report,
}
memory = {role: data for role,data in slope.items() if any(v >= 1 for v in data.values())}
result = {
    "raw_sha256": hashlib.sha256(raw).hexdigest(),
    "source": report.get("commit"),
    "raw_passed": report.get("passed"),
    "duration": report.get("elapsed_seconds"),
    "matches": game_count,
    "operations": report.get("operations"),
    "errors": report.get("business_errors"),
    "realtime_retries": report.get("wall_step_retries"),
    "elapsed_samples": len(report.get("samples") or []),
    "normal_gates_without_local_disk_ack": ordinary,
    "raw_slo_failures": misses,
    "local_disk_ack_eligible_for_waiver": bool(only_eligible),
    "same_volume_idle_fdatasync_p99_ms":sample["p99_ms"],
    "exact_two_serial_sync_windows_over_10ms":phase["sum_over_10ms"],
    "exact_two_serial_sync_windows_total":phase["exact_two_lobby_sync_windows"],
    "steady_resource_failures": memory,
    "official_error": report.get("error_detail") or report.get("error"),
    "ordinary_gates_passed_excluding_independently_witnessed_disk_ack":all(ordinary.values()),
}
args.output.write_text(json.dumps(result,indent=2)+"\n")
print(json.dumps(result))

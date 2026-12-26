#!/usr/bin/env python3
"""Offline Day36 schedule/observation draft, NOT a real chaos implementation.

No service is started, signalled, built, or simulated. The real production-
supervisor/PG/bot/proxy adapter described in acceptance-plan.json is still missing.
This CLI can emit the frozen schedule or audit a future adapter's observations.
"""
import argparse
from collections import Counter, deque
import json
from pathlib import Path

CACHE = Path(__file__).resolve().parent


def audit(report, plan, schedule):
    errors = []
    def require(ok, message):
        if not ok:
            errors.append(message)
    require(plan["source"]["freeze_ready"], "canonical source/binaries are not yet frozen for real execution")
    require(report.get("scope") == "real-six-process-production-supervisor", "missing real supervisor scope")
    require(report.get("simulated") is False, "simulation cannot satisfy real acceptance")
    require(report.get("manual_role_restarts") == 0, "manual child restart cannot satisfy supervisor recovery")
    require(report.get("source_commit") == plan["source"]["head"], "source commit mismatch")
    require(report.get("source_before") == report.get("source_after") and
            bool(report.get("source_before")), "source changed or source manifest missing")
    require(report.get("binary_before") == report.get("binary_after") and
            len(report.get("binary_before", {})) >= 4, "four real ELF manifests missing or changed")
    require(set(report.get("real_process_roles", [])) ==
            {"storage", "auth", "lobby", "gateway", "room-a", "room-b"}, "six real role inventory missing")
    windows = report.get("random_windows", [])
    require(len(windows) == 100, "exact100 planned windows required; failed/unexecuted cases remain failures")
    seen_matches, last_t0 = set(), None
    for planned, row in zip(schedule["windows"], windows):
        key = str(planned["index"])
        require(row.get("index") == planned["index"] and row.get("role") == planned["role"] and
                row.get("signal") == "SIGKILL", key + ": planned random victim/signal changed")
        t0 = row.get("kill_t0_ns")
        if not isinstance(t0, int):
            errors.append(key + ": missing monotonic kill t0")
            continue
        if last_t0 is not None:
            require(t0 - last_t0 >= 35_000_000_000, key + ": kill spacing violated")
        last_t0 = t0
        for field, seconds in [("business_recovered_at_ns", 10), ("all_old_routes_invalid_at_ns", 30),
                               ("settlement_verified_at_ns", 30), ("assets_verified_at_ns", 35)]:
            when = row.get(field)
            require(isinstance(when, int) and t0 <= when <= t0 + seconds * 1_000_000_000,
                    key + ": " + field + " missing/outside absolute deadline")
        before, after = row.get("old_process", {}), row.get("new_process", {})
        require(all(isinstance(before.get(k), int) for k in ("pid", "start_ticks", "pgid", "session")),
                key + ": live-before-kill PID birth/group metadata missing")
        require(isinstance(after.get("pid"), int) and isinstance(after.get("start_ticks"), int) and
                (after.get("pid"), after.get("start_ticks")) != (before.get("pid"), before.get("start_ticks")),
                key + ": real replacement identity missing")
        require(row.get("same_session_ack") is True and row.get("durable_tick_progress") is True,
                key + ": readiness without public business recovery is insufficient")
        inventory = row.get("affected_old_routes", [])
        require(row.get("route_inventory_complete") is True and
                row.get("expected_affected_old_route_count") == len(inventory), key + ": route inventory incomplete")
        for route in inventory:
            when = route.get("invalidated_at_ns")
            require(isinstance(when, int) and t0 <= when <= t0 + 30_000_000_000 and
                    route.get("negative_probe_typed_stale") is True and
                    route.get("canonical_stale_commits") == 0 and route.get("revived") is False,
                    key + ": affected stale tuple was not proven invalid within30s")
        match_id = row.get("match_id")
        require(isinstance(match_id, int) and match_id > 0 and match_id not in seen_matches,
                key + ": fresh real managed match required")
        seen_matches.add(match_id)
        require(row.get("pg_completed_match_id") == match_id and
                row.get("pg_committed_settlement_count") == 1 and row.get("pg_outbox_count") == 1,
                key + ": unique real match/settlement/outbox facts missing")
        initial, final = row.get("inventory_before", {}), row.get("inventory_after", {})
        require(bool(initial) and bool(final), key + ": full canonical inventory snapshots missing")
        for asset in set(initial) | set(final) | {"42:1", "43:1"}:
            expected = 10 if asset in ("42:1", "43:1") else 0
            require(isinstance(initial.get(asset, 0), int) and isinstance(final.get(asset, 0), int) and
                    final.get(asset, 0) - initial.get(asset, 0) == expected,
                    key + ": asset difference after legitimate reward is nonzero: " + asset)
    admissions = report.get("supervisor_restart_admissions", [])
    require(len(admissions) == 100, "random phase must contain exactly100 actual admissions; unexpected exits fail")
    require(Counter(item.get("role") for item in admissions) ==
            Counter(item["role"] for item in schedule["windows"]), "restart admission role distribution changed")
    recent = deque()
    for item in sorted(admissions, key=lambda item: item.get("monotonic_seconds", -1)):
        now = item.get("monotonic_seconds")
        if not isinstance(now, (int, float)):
            errors.append("admission lacks supervisor monotonic timestamp")
            continue
        while recent and now >= recent[0] + 60:
            recent.popleft()
        recent.append(now)
        require(len(recent) <= 5, "supervisor exceeded5 admissions per rolling60s")
    require(report.get("all_raw_attempts_retained") is True, "raw failed/unexecuted attempts must be retained")
    require(report.get("cleanup_assert_joined") is True and report.get("runner_resources_restored") is True,
            "owned process/resource cleanup not proven")
    return dict(random100_observation_audit_passed=not errors, errors=errors,
                windows_observed=len(windows), full_day36_acceptance=False,
                remaining_gates=["separate real Gateway+Room pair", "permanent bad config", "real EROFS",
                                 "bounded route-delay injection", "runbook", "review raw provenance/SQL evidence"],
                note="An offline report audit never substitutes for running the real six-process adapter.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--emit-frozen-schedule", action="store_true")
    group.add_argument("--audit-observations", type=Path)
    group.add_argument("--run-real", action="store_true")
    args = parser.parse_args()
    if args.run_real:
        parser.error("real adapter not implemented; no services started or simulated; see acceptance-plan.json")
    plan = json.loads((CACHE / "acceptance-plan.json").read_text())
    schedule = json.loads((CACHE / "schedule.json").read_text())
    if args.emit_frozen_schedule:
        print(json.dumps(schedule, indent=2))
        return 0
    result = audit(json.loads(args.audit_observations.read_text()), plan, schedule)
    print(json.dumps(result, indent=2))
    return 0 if result["random100_observation_audit_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

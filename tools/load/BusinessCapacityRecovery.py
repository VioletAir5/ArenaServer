"""Validate a time-continuous normal overload-to-safe transition."""
from dataclasses import dataclass
import math

from BusinessBaseline import artifact, read
from BusinessCapacity import MIN_RUNG_NS, QUEUE_ROLES, Plateau, observations, reconcile_workload, records, with_runtime_slos
from BusinessLoad import require


@dataclass(frozen=True)
class Recovery:
    deadline_ns: int
    stable_ns: int

    def __post_init__(self):
        require(type(self.deadline_ns) is int and type(self.stable_ns) is int
                and self.deadline_ns > 0 and self.stable_ns > 0
                and self.deadline_ns + self.stable_ns <= MIN_RUNG_NS, "recovery_windows")


def safe_plateau(pressure, ceiling):
    require(math.isfinite(ceiling) and ceiling > 0, "safe_rate_ceiling")
    period_ms = max(pressure.period_ms + 1, math.ceil(1000 / ceiling))
    if 1000 / period_ms > ceiling:
        period_ms += 1
    cohorts = (MIN_RUNG_NS + period_ms * 1_000_000 - 1) // (period_ms * 1_000_000)
    return Plateau("safe", period_ms, cohorts)


def exposure(path, cutover, end, queue_limits, policy):
    """Find a common interval of observed healthy queue depth after cutover."""
    valid_since, latest = {}, {}
    recovery = None
    elevated = set()
    rows = sorted(records(path), key=lambda row: row["monotonic_ns"])
    for row in rows:
        role, observed = row["role"], row["monotonic_ns"]
        if role not in queue_limits or observed < cutover or observed > end:
            continue
        if row["queue_depth"] > queue_limits[role]:
            elevated.add(role)
            valid_since.pop(role, None)
            continue
        latest[role] = observed
        valid_since.setdefault(role, observed)
        if len(valid_since) == len(queue_limits) and recovery is None:
            healthy_since = max(valid_since.values())
            confirmed_through = min(latest.values())
            if confirmed_through - healthy_since >= policy.stable_ns:
                recovery = healthy_since - cutover
    return dict(steady_queue_thresholds=queue_limits,
                roles_exceeding_steady_threshold_after_cutover=sorted(elevated),
                observed_recovery_ns=recovery,
                recovered_within_deadline=recovery is not None and recovery <= policy.deadline_ns)


def first_offer(directory):
    path = directory / "0/requests.jsonl"
    if path.is_file():
        return next((row["write_completed_ns"] for row in records(path) if row["phase"] == "login"
                     and row.get("write_completed_ns") is not None), None)
    return None


def analyze(root, policy, limits, spec, pressure, safe, previous, breached, inflight, ceiling):
    """Combine recorded jobs, queue counters and the scheduler handoff."""
    workload = root / "load"
    cutover_path = workload / "cutover.json"
    cutover = read(cutover_path)
    stages = (pressure, safe)
    high, low = (reconcile_workload(workload / step.name, step, limits, spec) for step in stages)
    switch = cutover["due_ns"]
    require(high["end_ns"] == low["origin_ns"] == switch and cutover["seen_ns"] >= switch
            and cutover["inflight_limit"] == inflight, "recovery_cutover_mismatch")
    active = cutover["pressure_active_cohorts"]
    require(isinstance(active, list) and all(type(i) is int and 0 <= i < pressure.cohorts for i in active)
            and len(active) == len(set(active)) <= inflight, "recovery_active_cohorts")
    require(safe.planned_rate <= ceiling and safe.period_ms > pressure.period_ms, "safe_rate_exceeds_ceiling")

    tape = workload / "observations.jsonl"
    max_gap = limits.max_observation_gap_ns
    services = observations(tape, high["origin_ns"], low["end_ns"], max_gap)
    high_services = observations(tape, high["origin_ns"], switch, max_gap)
    low_services = observations(tape, switch, low["end_ns"], max_gap)
    high = dict(with_runtime_slos(high, high_services, limits), services=high_services)
    low = dict(with_runtime_slos(low, low_services, limits), services=low_services)
    require(all((stats["pid"], stats["start_ticks"]) ==
                (previous["services"][role]["pid"], previous["services"][role]["start_ticks"])
                for role, stats in services.items()), "recovery_service_changed")
    queues = exposure(tape, switch, low["end_ns"],
                      {role: previous["services"][role]["peak_queue_depth"] for role in QUEUE_ROLES}, policy)
    offer = first_offer(workload / safe.name)
    prompt = offer is not None and switch <= offer < switch + safe.period_ns
    pending = []
    if prompt:
        for i in active:
            trace = workload / pressure.name / str(i) / "requests.jsonl"
            if any(row["terminal_ns"] >= offer for row in records(trace)):
                pending.append(i)

    issues = []
    if high["generator_limitations"]:
        issues.append("pressure_generator_limited")
    if not set(high["slo_breaches"]) & set(breached["slo_breaches"]):
        issues.append("pressure_breach_not_reproduced")
    if high["missing_required_runtime_slos"] or low["missing_required_runtime_slos"]:
        issues.append("runtime_slo_coverage")
    if high["uncontrolled_request_outcomes"] or low["uncontrolled_request_outcomes"]:
        issues.append("uncontrolled_request_outcomes")
    if low["generator_limitations"] or low["slo_breaches"] or low["missing_latency_scenarios"]:
        issues.append("safe_plateau_not_qualified")
    if not prompt or cutover["seen_ns"] > offer:
        issues.append("safe_first_offer_missed")
    if not pending:
        issues.append("no_real_pressure_carryover")
    if not queues["recovered_within_deadline"]:
        issues.append("queue_recovery_deadline")
    return dict(status="verified" if not issues else "unverified", issues=issues,
                planned_switch_ns=switch, observed_switch_ns=cutover["seen_ns"], first_safe_offer_ns=offer,
                pressure_active_cohorts=active, carried_pressure_cohorts=pending,
                pressure=high, safe=low, queues=queues, services=services,
                cutover=artifact(cutover_path), observation_trace=artifact(tape))

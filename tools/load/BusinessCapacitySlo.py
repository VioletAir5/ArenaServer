"""Capture Arena runtime SLI counters and summarize sampled 30-second windows."""
import re

from BusinessLoad import SECOND, require

HISTOGRAMS = {
    "arena_rpc_server_duration_seconds": "0.1",
    "arena_rpc_client_duration_seconds": "0.2",
    "arena_tick_durable_ack_lag_seconds": "0.01",
}
SERVER_RESULTS = "arena_rpc_server_results_total"
COUNTER = re.compile(r'([a-z_]+)\{service="([a-z]+)"(?:,(le|status)="([^"]+)")?\} (\d+)')
WINDOW_NS = 30 * SECOND
MIN_OUTCOMES = 20
ALERT_DURATION_NS = 15 * SECOND
MINIMUM_GOOD = {name: 99 for name in HISTOGRAMS} | {SERVER_RESULTS: 98}


def capture(text, service):
    """Keep the exact raw count and compliant count for each fixed SLI."""
    counts, within, statuses = {}, {}, {}
    for line in text.splitlines():
        match = COUNTER.fullmatch(line)
        if not match:
            continue
        name, label, extra, value, count = match.groups()
        family, _, suffix = name.rpartition("_")
        if family in HISTOGRAMS and suffix == "count" and extra is None:
            target, key = counts, family
        elif family in HISTOGRAMS and suffix == "bucket" and extra == "le" and value == HISTOGRAMS[family]:
            target, key = within, family
        elif name == SERVER_RESULTS and extra == "status":
            target, key = statuses, value
        else:
            continue
        require(label == service and key not in target, "slo_counter_service_or_duplicate")
        target[key] = int(count)
    if not counts and not within and not statuses:
        return None
    require(counts.keys() == within.keys() == HISTOGRAMS.keys()
            and statuses.keys() == {str(status) for status in range(13)}, "slo_counter_coverage")
    require(sum(statuses.values()) == counts["arena_rpc_server_duration_seconds"], "slo_server_result_count")
    return {name: [counts[name], within[name]] for name in HISTOGRAMS} | {
        SERVER_RESULTS: [sum(statuses.values()), statuses["0"]]
    }


def summarize(rows, origin, end):
    """Evaluate only windows measured inside this rate plateau."""
    if all("slo_counters" not in row for row in rows):
        return None
    require(all(row.get("slo_counters", {}).keys() == MINIMUM_GOOD.keys() for row in rows),
            "partial_slo_counter_series")
    result = {}
    for name, minimum_good in MINIMUM_GOOD.items():
        samples = [(row["monotonic_ns"], *row["slo_counters"][name]) for row in rows]
        previous_total = previous_good = 0
        for _, total, good in samples:
            require(type(total) is int and type(good) is int
                    and 0 <= good - previous_good <= total - previous_total, "slo_counter_regression")
            previous_total, previous_good = total, good
        samples = [sample for sample in samples if origin <= sample[0] <= end]
        if len(samples) < 2:
            result[name] = {"status": "insufficient_samples"}
            continue
        _, first_count, first_good = samples[0]
        _, last_count, last_good = samples[-1]
        start, eligible, longest = 0, 0, 0
        failing_since = None
        for now, count, good in samples:
            while start + 1 < len(samples) and samples[start + 1][0] <= now - WINDOW_NS:
                start += 1
            then, old_count, old_good = samples[start]
            window_count = count - old_count
            if now - then < WINDOW_NS or window_count < MIN_OUTCOMES:
                failing_since = None
                continue
            eligible += 1
            if (good - old_good) * 100 >= window_count * minimum_good:
                failing_since = None
                continue
            if failing_since is None:
                failing_since = now
            longest = max(longest, now - failing_since)
        status = "insufficient_samples"
        if eligible:
            status = "alert" if longest >= ALERT_DURATION_NS else "within_alert_budget"
        result[name] = dict(status=status, observed=last_count - first_count,
                            compliant=last_good - first_good, windows=eligible, window_ns=WINDOW_NS,
                            minimum_outcomes=MIN_OUTCOMES, minimum_compliant_percent=minimum_good,
                            alert_duration_ns=ALERT_DURATION_NS, longest_alert_condition_ns=longest)
        if name in HISTOGRAMS:
            result[name]["cutoff_seconds"] = float(HISTOGRAMS[name])
    return result

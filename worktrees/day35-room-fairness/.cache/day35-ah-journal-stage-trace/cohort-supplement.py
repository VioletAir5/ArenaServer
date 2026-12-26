#!/usr/bin/env python3
"""Prepared only. Offline common-transaction supplement; never launches native work."""
import argparse
import collections
import csv
import hashlib
import json
import math
from pathlib import Path

PHASES = {5: "working", 6: "builders", 7: "advance_cutoffs",
          8: "freeze", 9: "encode", 10: "admit"}
WAIT_KINDS = {31, 36}
FROZEN = {
    "schema.json": "81c3fa17194416f44a193d48551473a123cebd7ad53bbfa76a41cabb33841542",
    "trace.h": "1eb1e319c2cbc925a85027068dc39bf726722d98a0a57163dd6aaea224ee2ef2",
    "LobbyAuthority.trace.cpp": "cc05b8d1bb6f5a0af6106ac777a719b388a672c95d8cb1fd70a6273b6bfd11f4",
    "AtomicJournal.trace.cpp": "b5df1960626c92c25dc045b8654d1280337f3ee622ef20aac2c684f6a57cb15d",
    "analyze.py": "79a62c83a6dbd785fcd941222e6b1f1dc3f3ed4f1d2986dca76ce1e51e540e7e",
}
FIELDS = ["kind", "transaction", "journal", "job", "revision",
          "wall_begin", "wall_end", "cpu_begin", "cpu_end", "pid", "tid",
          "arg0", "arg1"]


def distribution(values):
    values = sorted(values)
    if not values:
        return {"count": 0, "sum_ns": 0}
    return {"count": len(values), "sum_ns": sum(values),
            "p50_ns": values[math.ceil(len(values) * 0.50) - 1],
            "p99_ns": values[math.ceil(len(values) * 0.99) - 1],
            "max_ns": values[-1]}


def measure(row, domain):
    return row[6] - row[5] if domain == "wall" else row[8] - row[7]


def exactly_one(group, kind):
    values = group.get(kind, [])
    return values[0] if len(values) == 1 else None


def args_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("log", type=Path)
    parser.add_argument("--analysis", required=True, type=Path,
                        help="Successful frozen analyze.py trace-analysis.json for this log")
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--t0", required=True, type=int, help="Original formal T0 MONO ns")
    parser.add_argument("--t1", required=True, type=int, help="Original formal T1 MONO ns")
    parser.add_argument("--out", required=True, type=Path)
    return parser.parse_args()


def main():
    args = args_parser()
    here = Path(__file__).resolve().parent
    issues = []

    def check(condition, message):
        if not condition:
            issues.append(message)

    check(0 <= args.t0 < args.t1, "invalid formal interval")
    for name, digest in FROZEN.items():
        check(hashlib.sha256((here / name).read_bytes()).hexdigest() == digest,
              "frozen input changed: " + name)
    base = json.loads(args.analysis.read_text())
    check(base.get("trace_valid") is True, "base analyzer did not validate trace")
    check(base.get("schema") == 1 and base.get("row_fields") == 14,
          "base analyzer schema mismatch")
    check(base.get("pid") == args.pid, "base analyzer PID mismatch")
    raw = args.log.read_bytes()
    rows = []
    journals = {}
    footers = []
    header_count = 0
    for line in raw.decode(errors="replace").splitlines():
        if line.startswith("D35_ROW "):
            fields = line.split()
            if len(fields) != 14:
                issues.append("raw row shape is not EXACT14")
                continue
            try:
                row = list(map(int, fields[1:]))
            except ValueError:
                issues.append("raw row nonnumeric")
                continue
            check(all(0 <= v <= 2**64 - 1 for v in row), "row out of uint64 range")
            check(row[9] == args.pid and row[10] > 0, "foreign PID or invalid TID")
            check(row[6] >= row[5] and row[8] >= row[7], "reversed clock interval")
            if row[0] in WAIT_KINDS:
                check(row[7] == row[8] == 0, "cross-thread wait has CPU")
            rows.append(row)
        elif line.startswith("D35_JOURNAL "):
            fields = line.split(" ", 8)
            if len(fields) != 9:
                issues.append("journal metadata shape")
                continue
            try:
                ident, api, state, closed, conflicts, rejected, io = map(int, fields[1:8])
            except ValueError:
                issues.append("journal metadata nonnumeric")
                continue
            check(ident not in journals, "duplicate journal generation")
            check(closed == 1, "journal not physically closed")
            journals[ident] = {"instance_id": ident, "api": api, "state": state,
                              "directory": fields[8], "closed": closed,
                              "conflicts": conflicts, "rejected": rejected,
                              "ioFailures": io}
        elif line.startswith("D35_TRACE_FOOTER "):
            try:
                footers.append(dict((k, int(v)) for k, v in
                                    (word.split("=", 1) for word in line.split()[1:])))
            except ValueError:
                issues.append("footer malformed")
        elif line.startswith("D35_TRACE_HEADER "):
            header_count += 1
            check("schema=1 " in line and "row_fields=14 " in line, "header schema mismatch")
    check(header_count == 1 and len(footers) == 1, "header/footer count")
    if footers:
        footer = footers[0]
        check(footer.get("rows") == len(rows), "footer rows mismatch")
        check(footer.get("pid") == args.pid, "footer foreign PID")
        for key in ("overflow", "errors", "unready", "unclosed"):
            check(footer.get(key) == 0, "footer " + key)
        for key in ("barrier", "physical_closed"):
            check(footer.get(key) == 1, "footer " + key)
    check(base.get("rows") == len(rows), "base/raw row count mismatch")
    base_instances = {v["id"]: v for v in base.get("instances", [])}
    check(set(base_instances) == set(journals), "base/raw journal generations mismatch")
    for ident, journal in journals.items():
        old = base_instances.get(ident, {})
        for key in ("api", "state", "directory", "closed", "conflicts", "rejected", "ioFailures"):
            check(old.get(key) == journal[key], "base/raw journal metadata mismatch")
    generations = collections.defaultdict(list)
    for ident, journal in journals.items():
        generations[journal["directory"]].append(ident)
    for ids in generations.values():
        for ordinal, ident in enumerate(sorted(ids), 1):
            journals[ident]["directory_generation"] = ordinal
    tx = collections.defaultdict(lambda: collections.defaultdict(list))
    jobs = collections.defaultdict(lambda: collections.defaultdict(list))
    for row in rows:
        if row[0] < 30:
            tx[row[1]][row[0]].append(row)
        else:
            jobs[(row[2], row[3])][row[0]].append(row)
    owner_tids = {r[10] for r in rows if r[0] < 30}
    check(len(owner_tids) == 1, "not one AH owner TID")
    common = []
    excluded = collections.Counter()
    fully_inside = 0
    crossing = 0
    for ident, group in tx.items():
        whole = exactly_one(group, 1)
        if not whole:
            if group.get(1):
                issues.append("duplicate whole transaction")
            continue
        if not (args.t0 <= whole[5] and whole[6] <= args.t1):
            if whole[5] < args.t1 and whole[6] > args.t0:
                crossing += 1
            continue
        fully_inside += 1
        mode = exactly_one(group, 2)
        phase_rows = {kind: exactly_one(group, kind) for kind in PHASES}
        if not mode:
            excluded["no_mode_early_out"] += 1
            continue
        if whole[11] != 1:
            excluded["did_not_reach_admit_outcome_" + str(whole[11])] += 1
            continue
        if any(v is None for v in phase_rows.values()):
            excluded["missing_or_duplicate_phase"] += 1
            issues.append("reached-admit whole lacks one of six unique phases")
            continue
        shapes = [r for r in group.get(3, []) if r[4] == whole[4]]
        shape = max(shapes, key=lambda r: r[5]) if shapes else None
        scheduled = exactly_one(group, 4)
        store = exactly_one(group, 14)
        if not shape or not scheduled or not store:
            excluded["missing_batch_metadata"] += 1
            issues.append("complete admitted phase set lacks actual batch metadata")
            continue
        ordered = sorted(phase_rows.values(), key=lambda r: r[5])
        for row in ordered:
            check(row[10] == whole[10], "phase owner changed")
            check(whole[5] <= row[5] <= row[6] <= whole[6], "phase outside full whole")
        for first, second in zip(ordered, ordered[1:]):
            check(first[6] <= second[5], "same transaction phases overlap")
        cpu_parts = sum(measure(r, "cpu") for r in ordered)
        wall_parts = sum(measure(r, "wall") for r in ordered)
        check(cpu_parts <= measure(whole, "cpu"), "phase CPU exceeds whole")
        check(wall_parts <= measure(whole, "wall"), "phase wall exceeds whole")
        check(phase_rows[10][12] == 0, "nested admission context")
        accepted = [r for r in group.get(12, []) if r[11] in (100, 101)]
        admission = ("accepted" if accepted[0][11] == 100 else "rejected") if len(accepted) == 1 else "no_commit_return_marker"
        callbacks = exactly_one(group, 11)
        canonical = exactly_one(group, 16)
        common.append({"transaction": ident, "mode": "roomOnly" if mode[11] else "full",
                       "commands": shape[12], "jobs": shape[11],
                       "scheduled": scheduled[11], "blocked": scheduled[12],
                       "admission": admission, "whole": whole, "phases": phase_rows,
                       "canonical": canonical, "callback": callbacks,
                       "store_api": store[11]})
    def summarize(cohort):
        result = {"transactions": len(cohort), "transaction_ids": [v["transaction"] for v in cohort]}
        for domain in ("cpu", "wall"):
            whole_values = [measure(v["whole"], domain) for v in cohort]
            whole_sum = sum(whole_values)
            stage = {name: distribution([measure(v["phases"][kind], domain) for v in cohort])
                     for kind, name in PHASES.items()}
            residual = [measure(v["whole"], domain) -
                        sum(measure(r, domain) for r in v["phases"].values()) for v in cohort]
            for value in stage.values():
                value["same_cohort_whole_share"] = value["sum_ns"] / whole_sum if whole_sum else None
            result[domain] = {"whole": distribution(whole_values),
                              "phases": stage, "residual": distribution(residual)}
        return result
    by_mode = {}
    by_batch = []
    groups = collections.defaultdict(list)
    for record in common:
        groups[(record["mode"], record["commands"], record["scheduled"], record["admission"])].append(record)
    for mode in ("full", "roomOnly"):
        by_mode[mode] = summarize([v for v in common if v["mode"] == mode])
    for (mode, commands, scheduled, admission), values in sorted(groups.items()):
        by_batch.append({"mode": mode, "commands": commands, "scheduled": scheduled,
                         "admission": admission, **summarize(values)})
    common_by_id = {v["transaction"]: v for v in common}
    common_ids = set(common_by_id)
    linked = []
    journal_stage_rows = collections.defaultdict(list)
    for (journal_id, job_id), group in jobs.items():
        enq = exactly_one(group, 30)
        if not enq or enq[1] not in common_ids:
            continue
        journal = journals.get(journal_id)
        if not journal:
            issues.append("unregistered journal")
            continue
        record = common_by_id[enq[1]]
        check(record["store_api"] == journal["api"], "AH API -> registered journal mismatch")
        check(enq[4] == record["whole"][4], "AH source -> journal expected revision mismatch")
        for values in group.values():
            for row in values:
                check(row[1:5] == enq[1:5], "job association changed")
        outcome = exactly_one(group, 38)
        sync = exactly_one(group, 34)
        posted = exactly_one(group, 36)
        callback = record["callback"]
        canonical = record["canonical"]
        link = {"transaction": enq[1], "instance_id": journal_id,
                "directory": journal["directory"],
                "directory_generation": journal["directory_generation"],
                "job": job_id, "expected_revision": enq[4],
                "ah_next_revision": enq[4] + 1,
                "journal_result": outcome[11] if outcome else None,
                "canonical_schedule_seen": canonical is not None}
        for name, row, index in [("sync_end", sync, 6), ("before_post", posted, 5),
                                 ("posted_owner_entry", posted, 6),
                                 ("ah_callback_entry", callback, 5),
                                 ("after_canonical_schedule_upper", canonical, 5)]:
            link[name] = row[index] if row else None
        intervals = [("sync_to_before_post", "sync_end", "before_post"),
                     ("before_post_to_owner_entry", "before_post", "posted_owner_entry"),
                     ("sync_to_ah_callback_entry", "sync_end", "ah_callback_entry"),
                     ("ah_callback_to_canonical_upper", "ah_callback_entry",
                      "after_canonical_schedule_upper")]
        for name, a, b in intervals:
            value = link[b] - link[a] if link[a] is not None and link[b] is not None else None
            check(value is None or value >= 0, "negative linked MONO interval")
            link[name + "_ns"] = value
        linked.append(link)
        # The exact same linked AH transaction cohort is used for journal stages.
        # A successful job must have all normal I/O stages; failed paths stay explicit.
        if outcome and outcome[11] == 0:
            required = (31, 32, 33, 34, 35, 36, 37)
            check(all(exactly_one(group, k) is not None for k in required),
                  "successful linked job missing journal stage")
        for kind, values in group.items():
            for row in values:
                journal_stage_rows[(journal_id, kind)].append(row)
    journal_summary = []
    for ident, journal in sorted(journals.items()):
        stages = {}
        for kind, name in [(31, "queue"), (32, "snapshot_prepare"), (33, "write"),
                           (34, "fdatasync"), (35, "publish"), (36, "delivery_queue"),
                           (37, "deliver_inclusive"), (39, "compaction")]:
            values = journal_stage_rows.get((ident, kind), [])
            stages[name] = {d: distribution([measure(r, d) for r in values])
                            for d in ("wall", "cpu")}
        matching = [r for r in linked if r["instance_id"] == ident]
        journal_summary.append({**journal, "linked_transactions": len(matching),
            "stages": stages,
            "linked_mono_intervals": {name: distribution([r[name] for r in matching if r[name] is not None])
                for name in ("sync_to_before_post_ns", "before_post_to_owner_entry_ns",
                             "sync_to_ah_callback_entry_ns", "ah_callback_to_canonical_upper_ns")}})
    check(len(linked) == len({v["transaction"] for v in linked}),
          "multiple actual journal jobs for one AH transaction")
    accepted_ids = {v["transaction"] for v in common if v["admission"] == "accepted"}
    check(accepted_ids <= {v["transaction"] for v in linked},
          "accepted AH transaction lacks actual enqueued journal job")
    summary = {
        "supplement_valid": not issues, "issues": issues,
        "native_log_sha256": hashlib.sha256(raw).hexdigest(),
        "base_analysis_sha256": hashlib.sha256(args.analysis.read_bytes()).hexdigest(),
        "frozen_source_pins": FROZEN, "pid": args.pid,
        "interval": {"t0": args.t0, "t1": args.t1,
                     "convention": "T0<=whole.begin and whole.end<=T1; measured duration is [begin,end)"},
        "cohort": {"fully_inside_wholes": fully_inside, "boundary_crossing_excluded": crossing,
                   "complete_six_phase_wholes": len(common), "other_wholes": dict(excluded),
                   "selection": "whole.arg0=1, exact mode/actual batch metadata, six unique phases. Admission results remain separate."},
        "all_common": summarize(common), "by_mode": by_mode, "by_batch": by_batch,
        "journal_by_instance_and_directory_generation": journal_summary,
        "interpretation": [
            "All phase sums/shares use exactly the same whole transaction ID cohort.",
            "CPU shares divide summed THREAD_CPU phase ns by summed THREAD_CPU whole ns only.",
            "Wall shares separately divide summed disjoint MONO phase durations by summed same-cohort whole MONO durations; not global service duty.",
            "Journal stages linked to this cohort may end after T1; never silently apply a separate per-phase interval filter.",
            "fdatasync is only its isolated call bracket; sync-to-beforePost also contains publish/result preparation.",
            "beforePost-to-postedEntry includes boost::asio::post allocation/submission and executor waiting; not pure queue waiting.",
            "AH callback entry-to-AfterCanonicalSchedule is an upper-bound bracket after actual canonical scheduling notification; original ACK timestamp is unchanged.",
            "Journal success alone is not canonical ACK; canonical point absence stays explicit.",
            "CallbackTail and JournalDeliver are inclusive; never add them to disjoint AH owner phase totals.",
            "This is a diagnostic instrumented-run supplement, not formal SLO acceptance."
        ]}
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "common-cohort-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    exports = []
    for record in common:
        row = {k: record[k] for k in ("transaction", "mode", "commands", "jobs", "scheduled",
                                      "blocked", "admission")}
        for domain in ("cpu", "wall"):
            row["whole_" + domain + "_ns"] = measure(record["whole"], domain)
            for kind, name in PHASES.items():
                row[name + "_" + domain + "_ns"] = measure(record["phases"][kind], domain)
            row["residual_" + domain + "_ns"] = (row["whole_" + domain + "_ns"] -
                sum(row[name + "_" + domain + "_ns"] for name in PHASES.values()))
        exports.append(row)
    for filename, values in (("common-transactions.csv", exports),
                              ("same-tx-journal-links.csv", linked)):
        if values:
            with (args.out / filename).open("w", newline="") as output:
                writer = csv.DictWriter(output, fieldnames=list(values[0]))
                writer.writeheader()
                writer.writerows(values)
    print(json.dumps({"supplement_valid": not issues, "common_transactions": len(common),
                      "issues": issues[:20]}))
    return 0 if not issues else 2


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Offline-only schema-3 AH/Journal attribution; never starts native code.

Prepare-only by default. --execute requires a terminal supervisor evidence file.
One explicit transaction intersection supplies every AH phase sum and CPU share.
Diagnostic completeness does not establish the original business/SLO gates.
"""
import argparse
import bisect
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import statistics

TAG = "[DEBUG-DAY35-EE1]"
SOURCE = "ee1ef5b19c94d7eaa0058d1145df98eff12c94db"
HELPER = "cccd71ba224a830c5545c46a45d7da0e19b6a280a2701fb1249681863cd1832f"
FIELDS = "kind transaction journal job revision wallBegin wallEnd cpuBegin cpuEnd pid tid arg0 arg1".split()
KINDS = set(range(1, 26)) | set(range(30, 40)) | {41,42,43,44,45}
TOP = (5, 6, 7, 8, 9, 10)
CAPACITY = 524288
SCHEMA_SHA = "33971a9c90548aa073910f5429ed969d5b2375183b49cfe7b4ff01efa73c5a59"
TRACE_HEADER_SHA = "793763b8ccadafb957db2f84346286c6ea3d9495661356cb119b1260ba23dc6f"


def require(value, reason):
    if not value:
        raise ValueError(reason)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def fields(line):
    result = {}
    for token in line.split()[1:]:
        if "=" in token:
            key, value = token.split("=", 1)
            require(key not in result, "duplicate key: " + key)
            result[key] = int(value) if value.isdigit() else value
    return result


def duration(row, clock="cpu"):
    return row[clock + "End"] - row[clock + "Begin"]


def summary(values):
    values = sorted(values)
    if not values:
        return {"count": 0, "sum_ns": 0}
    # Individual distributions are never added to estimate combined latency.
    return {"count": len(values), "sum_ns": sum(values), "mean_ns": statistics.mean(values),
            "min_ns": values[0], "p50_ns": values[(len(values)-1)//2],
            "p99_ns": values[(99 * len(values) + 99)//100 - 1], "max_ns": values[-1]}


def read_trace(path):
    rows, headers, footers, journals = [], [], [], {}
    with path.open(errors="strict") as source:
        for number, line in enumerate(source, 1):
            if not line.startswith(TAG):
                continue
            tokens = line.rstrip().split()
            require(len(tokens) >= 2 and tokens[0] == TAG, f"bad tag line {number}")
            marker = tokens[1]
            if marker == "D35_ROW":
                require(len(tokens) == 15 and all(x.isdigit() for x in tokens[2:]),
                        f"schema3 requires EXACT15 raw fields at line {number}")
                require(len(rows) < CAPACITY, "trace exceeds static524288-row bound")
                row = dict(zip(FIELDS, map(int, tokens[2:])))
                require(row["kind"] in KINDS and all(x <= 2**64-1 for x in row.values()), "unknown kind/u64 overflow")
                require(row["wallEnd"] >= row["wallBegin"] and row["cpuEnd"] >= row["cpuBegin"], "reversed interval")
                if row["kind"] in (31, 36):
                    require(row["cpuBegin"] == row["cpuEnd"] == 0, "waiting must have MONO-only timestamps")
                rows.append(row)
            elif marker in ("D35_TRACE_HEADER", "D35_TRACE_FOOTER"):
                (headers if marker.endswith("HEADER") else footers).append(fields(" ".join(tokens[1:])))
            elif marker == "D35_JOURNAL":
                parts = line.rstrip().split(maxsplit=9)
                require(len(parts) == 10 and all(x.isdigit() for x in parts[2:9]), "bad journal registration")
                names = "id api state closed conflicts rejected io_failures".split()
                item = dict(zip(names, map(int, parts[2:9])))
                item["directory"] = parts[9]
                require(item["id"] not in journals and item["id"] and item["api"] and item["state"], "duplicate/zero registration")
                require(item["closed"] == 1, "Journal instance not closed")
                journals[item["id"]] = item
            else:
                raise ValueError("unknown schema3 marker " + marker)
    require(len(headers) == len(footers) == 1, "one normal-return header/footer required")
    header, footer = headers[0], footers[0]
    require(header.get("schema") == footer.get("schema") == 3 and header.get("row_fields") == 15 and header.get("numeric_fields") == 13, "schema mismatch")
    require(header.get("capacity") == CAPACITY and header.get("memory_bytes", 2**64) < 64*1024*1024, "static trace bound mismatch")
    require(footer.get("rows") == len(rows), "footer/raw row count mismatch")
    require(all(footer.get(k) == 0 for k in ("overflow", "errors", "unready", "unclosed", "link_collision")), "trace footer not complete/clean")
    require(footer.get("helper_barrier_hook") == "UNAVAILABLE" and footer.get("external_barrier_required") == 1, "unexpected helper hook contract")
    require(journals, "no Journal registrations")
    return rows, journals, header, footer


def unique(items, reason):
    require(len(items) == 1, reason + f" (found {len(items)})")
    return items[0]


def inside(row, outer):
    return row["pid"] == outer["pid"] and row["tid"] == outer["tid"] and outer["wallBegin"] <= row["wallBegin"] <= row["wallEnd"] <= outer["wallEnd"]


def analyze(run):
    evidence_path = run / "evidence.json"
    evidence = json.loads(evidence_path.read_text())
    require(evidence.get("source_commit") == SOURCE, "wrong source baseline")
    require(evidence.get("native_exit") is not None and not evidence.get("forced") and not evidence.get("raw_files_may_still_grow") and not evidence.get("signals_sent") and not evidence.get("ungraceful_close"), "run not terminal/natural")
    require(all(evidence.get(k) for k in ("all_processes_gone", "all_threads_gone", "group_gone", "hashes_stable_before_after")), "ownership/source closure not proven")
    require(evidence.get("fd_before") == evidence.get("fd_after") and evidence.get("threads_before") == evidence.get("threads_after"), "supervisor FD/thread mismatch")
    for name in ("native.log", "trace.stderr.log"):
        require(sha(run / name) == evidence["raw_files"][name]["sha256"], "raw file changed: " + name)
    rows, journals, header, footer = read_trace(run / "trace.stderr.log")
    native = defaultdict(list)
    with (run / "native.log").open() as source:
        for line in source:
            marker = line.split(" ", 1)[0]
            if marker in ("OWNERS_BARRIER", "PHYSICAL_BARRIER", "AUTOMATIC_INSTANCE"):
                native[marker].append(fields(line))
    require(len(native["OWNERS_BARRIER"]) == 2 and len(native["PHYSICAL_BARRIER"]) == 1 and all(x.get("proven") == 1 for marker in ("OWNERS_BARRIER", "PHYSICAL_BARRIER") for x in native[marker]), "original external barriers not proven")
    auto = unique(native["AUTOMATIC_INSTANCE"], "original automatic window")
    t0, t1 = auto["T0_ns"], auto["T1_ns"]
    require(t1-t0 == 60000000000 and t0-auto["warm_start_ns"] == 10000000000, "original10sWarm60sWindow changed")
    scope = evidence.get("actual_scope") or {}
    require(scope.get("normal_rooms") == 1000 and scope.get("hot_rooms") == 1 and scope.get("signed_players") == 2002 and scope.get("measure_seconds") == 60, "original_full_scope_missing_or_changed")
    owners = evidence["observed_processes"]
    pid = unique(owners, "one component process")["pid"]
    tids = {x["pid"] for x in evidence["observed_threads"]}
    require(footer["pid"] == footer["tid"] == pid, "footer owner mismatch")
    require(all(r["pid"] == pid and r["tid"] in tids for r in rows), "unobserved row PID/TID")
    bytx, byjob = defaultdict(list), defaultdict(list)
    for r in rows:
        bytx[r["transaction"]].append(r)
        if 30 <= r["kind"] <= 39:
            require(r["journal"] in journals and r["job"], "unregistered Journal/job")
            byjob[(r["journal"], r["job"])].append(r)
    # Registration address reuse across closed generations is legal; resolve the
    # instance through its exact queued job, then compare that instance's API.
    journal_jobs, journal_issues = {}, []
    for key, items in byjob.items():
        kinds = defaultdict(list)
        for r in items:
            kinds[r["kind"]].append(r)
        enqueue = unique(kinds[30], "unique successful enqueue")
        require(all((r["transaction"], r["revision"]) == (enqueue["transaction"], enqueue["revision"]) for r in items), "journal job tx/revision collision")
        require(enqueue["arg0"] == enqueue["revision"] + 1, "Journal expected/final revision mismatch")
        for k in (31,32,33,34,35,36,37,38):
            require(len(kinds[k]) <= 1, "duplicate Journal stage")
        outcome = kinds[38][0] if len(kinds[38]) == 1 else None
        require(outcome is not None, "global_Journal_outcome_missing")
        complete = outcome["arg0"] == 0 and all(len(kinds[k]) == 1 for k in (31,32,33,34,35,36,37))
        require(outcome["arg0"] != 0 or complete, "global_successful_Journal_job_incomplete")
        if complete:
            disk = {kinds[k][0]["tid"] for k in (31,32,33,34,35)}
            require(len(disk) == 1 and kinds[36][0]["tid"] == kinds[37][0]["tid"] == enqueue["tid"], "disk/owner thread invariant")
            require(next(iter(disk)) != enqueue["tid"], "disk/owner unexpectedly same thread")
            require(kinds[34][0]["wallEnd"] <= kinds[36][0]["wallBegin"] <= kinds[36][0]["wallEnd"] <= kinds[37][0]["wallBegin"], "delivery MONO chain order")
        else:
            journal_issues.append({"journal":key[0], "job":key[1], "tx":enqueue["transaction"], "outcome":outcome, "kinds":sorted(kinds)})
        journal_jobs[key] = {"enqueue":enqueue, "kinds":kinds, "complete_success":complete}
    contexts = defaultdict(list)
    for r in rows:
        if r["kind"] == 13:
            contexts[r["tid"]].append((r["wallBegin"],r["transaction"]))
    for values in contexts.values():
        values.sort()
    jobs_by_tx = defaultdict(list)
    for key, value in journal_jobs.items():
        jobs_by_tx[value["enqueue"]["transaction"]].append((key,value))
    global_bridges = {}
    for tx, items in bytx.items():
        admitted = [r for r in items if r["kind"] == 12 and r["arg0"] == 100]
        if not admitted:
            continue
        admission = unique(admitted,"global_duplicate_successful_admission")
        store = unique([r for r in items if r["kind"] == 14],"global_store_bridge_missing_or_duplicate")
        require(store["revision"] == admission["revision"],"global_admission_store_revision")
        linked = [(key,value) for key,value in jobs_by_tx[tx] if journals[key[0]]["api"] == store["arg0"] and value["enqueue"]["revision"]+1 == store["revision"]]
        key, job = unique(linked,"global_exact_store_API_tx_job_revision_bridge_missing_or_duplicate")
        require(job["enqueue"]["tid"] == store["tid"],"global_AH_Journal_owner_mismatch")
        callback = unique([r for r in items if r["kind"] == 11],"global_accepted_AH_callback_missing_or_duplicate")
        outcome = unique([r for r in items if r["kind"] == 12 and r["arg0"] < 100],"global_AH_callback_outcome_missing_or_duplicate")
        require(callback["revision"] == outcome["revision"] == store["revision"],"global_AH_callback_revision_mismatch")
        global_bridges[tx] = {"journal":key[0],"job":key[1],"api":store["arg0"],"expected_revision":store["revision"]-1,"final_revision":store["revision"],"bootstrap":bool(store["arg1"] & 2),"journal_result":job["kinds"][38][0]["arg0"],"AH_result":outcome["arg0"]}
    cohort, rejected = [], Counter()
    rejected_rows = []
    for tx, items in bytx.items():
        wholes = [r for r in items if r["kind"] == 1]
        if not wholes:
            continue  # bootstrap/admit-only generations reported below
        reason = None
        try:
            whole = unique(wholes, "duplicate AhWhole")
            require(t0 <= whole["wallBegin"] <= whole["wallEnd"] < t1, "outside_original_T0_T1")
            base = whole["revision"]
            scoped = [r for r in items if inside(r, whole)]
            k = defaultdict(list)
            for r in scoped:
                k[r["kind"]].append(r)
            # AhWhole.arg1 counts SAME-tx admit Context too. Only a genuinely
            # different transaction Context inside this scope contaminates it.
            ctx = contexts[whole["tid"]]
            left = bisect.bisect_left(ctx,(whole["wallBegin"],0))
            right = bisect.bisect_right(ctx,(whole["wallEnd"],2**64))
            require(not any(other != tx for _,other in ctx[left:right]), "nested_distinct_transaction")
            phase = {n:unique(k[n], "partial_or_duplicate_phase_"+str(n)) for n in TOP}
            require(all(phase[n]["revision"] == (base+1 if n == 10 else base) for n in TOP), "phase_revision")
            mode = unique(k[2], "missing_or_duplicate_mode")
            jobs = unique(k[17], "missing_or_duplicate_jobkinds")
            maintenance = unique(k[18], "missing_or_duplicate_maintenance")
            eligibility = unique(k[19], "missing_or_duplicate_eligibility")
            shape = unique([r for r in k[3] if r["revision"] == base and r["wallBegin"] >= phase[7]["wallEnd"]], "final_shape")
            scheduled = unique(k[4], "scheduled_shape")
            points = {n:unique(k[n], "bytes_or_store_"+str(n)) for n in (14,20,21,25)}
            require(all(r["revision"] == base+1 for r in points.values()), "final_revision")
            require(mode["revision"] == eligibility["revision"] == base, "mode_base_revision")
            attempt = bool(mode["arg0"] & 64)
            queue_local = bool(mode["arg0"] & 128)
            require(len(k[24]) <= 1 and len(k[41]) <= 1, "duplicate_draft_or_queue_maintenance_phase")
            require(not (attempt or queue_local) or len(k[24]) == 1, "draft_attempt_phase_missing")
            require(not queue_local or len(k[41]) == 1, "queue_local_final_phase_missing")
            require(not k[41] or len(k[24]) == 1, "queue_maintenance_without_closed_draft_phase")
            require(all(r["revision"] == base for n in (24,41,42) for r in k[n]), "new_phase_base_revision")
            require(all(r["revision"] == base+1 for n in (22,23) for r in k[n]), "nested_serialization_final_revision")
            require(all(r["arg0"] in (0,1) and r["arg1"] <= 8 for r in k[42]), "eligibility_actual_call_shape")
            if k[42]:require(eligibility["arg0"] == k[42][-1]["arg1"], "last_eligibility_reason_mismatch")
            top = list(phase.values()) + k[24] + k[41]
            ordered = sorted(top, key=lambda r:r["wallBegin"])
            require(all(a["wallEnd"] <= b["wallBegin"] and a["cpuEnd"] <= b["cpuBegin"] for a,b in zip(ordered,ordered[1:])), "top_phases_overlap")
            require(all(whole["cpuBegin"] <= r["cpuBegin"] <= r["cpuEnd"] <= whole["cpuEnd"] for r in top), "top_CPU_outside_Whole_same_TID")
            require(sum(duration(r) for r in top) <= duration(whole), "phase_cpu_exceeds_whole")
            parent41 = k[41][0] if k[41] else None
            require(all(inside(r,phase[9]) or (parent41 is not None and inside(r,parent41)) for r in k[22]), "CoreEncode_not_nested_in9_or41")
            require(all(inside(r,phase[9]) for r in k[23]), "MetaEncode_not_nested_in9")
            nested_pairs = [(r,phase[9] if inside(r,phase[9]) else parent41) for r in k[22]] + [(r,phase[9]) for r in k[23]]
            require(all(parent is not None and parent["cpuBegin"] <= r["cpuBegin"] <= r["cpuEnd"] <= parent["cpuEnd"] for r,parent in nested_pairs), "nested_same_TID_CPU_outside_parent")
            require(sum(duration(r) for n in (22,23) for r in k[n] if inside(r,phase[9])) <= duration(phase[9]), "nested_serialization_cpu_exceeds9")
            if parent41:require(sum(duration(r) for r in k[22] if inside(r,parent41)) <= duration(parent41), "nested_CoreEncode_cpu_exceeds41")
            freeze_children = {n:unique(k[n],"stage8_child_missing_or_duplicate_"+str(n)) for n in (43,44,45)}
            require(all(r["revision"] == base and inside(r,phase[8]) for r in freeze_children.values()), "stage8_child_TX_TID_base_MONO_parent_mismatch")
            require(all(phase[8]["cpuBegin"] <= r["cpuBegin"] <= r["cpuEnd"] <= phase[8]["cpuEnd"] for r in freeze_children.values()), "stage8_child_CPU_outside_parent")
            ordered_children = sorted(freeze_children.values(),key=lambda r:r["wallBegin"])
            require(all(a["wallEnd"] <= b["wallBegin"] and a["cpuEnd"] <= b["cpuBegin"] for a,b in zip(ordered_children,ordered_children[1:])), "stage8_children_overlap")
            require(sum(duration(r) for r in freeze_children.values()) <= duration(phase[8]), "stage8_children_CPU_sum_exceeds_parent")
            require(sum(duration(r,"wall") for r in freeze_children.values()) <= duration(phase[8],"wall"), "stage8_children_MONO_sum_exceeds_parent")
            store = points[14]
            require(not store["arg1"] & 2, "bootstrap_generation")
            linked = [(key,value) for key,value in jobs_by_tx[tx] if journals[key[0]]["api"] == store["arg0"] and value["enqueue"]["revision"] == base]
            key, journal = unique(linked, "missing_or_ambiguous_exact_journal_job")
            require(journals[key[0]]["api"] == store["arg0"] and journal["enqueue"]["revision"] == base, "exact_api_tx_expected_revision_join")
            require(journal["complete_success"], "journal_error_or_partial")
            require(journal["enqueue"]["tid"] == whole["tid"], "AH_owner_not_enqueue_owner")
            process_rows = [r for n in (32,33,34,35,39) for r in journal["kinds"][n]]
            process_rows.sort(key=lambda r:r["wallBegin"])
            require(all(a["wallEnd"] <= b["wallBegin"] and a["cpuEnd"] <= b["cpuBegin"] for a,b in zip(process_rows,process_rows[1:])), "Journal_process_stages_overlap")
            callbacks = [r for r in items if r["kind"] == 11 and r["revision"] == base+1]
            callback = unique(callbacks, "callback_partial_or_duplicate")
            outcome = unique([r for r in items if r["kind"] == 12 and r["arg0"] < 100], "AH_callback_outcome")
            require(outcome["arg0"] == 0 and outcome["arg1"] == base+1, "AH_callback_error")
            admitted = unique([r for r in items if r["kind"] == 12 and r["arg0"] >= 100], "AH_admission_outcome")
            require(admitted["arg0"] == 100, "AH_admission_error")
            upper = unique([r for r in items if r["kind"] == 16], "canonical_upper_missing")
            deliver = journal["kinds"][37][0]
            require(inside(callback,deliver) and inside(upper,callback), "AH_callback_canonical_containment")
            mode_name = "queueLocalMaintenance" if queue_local else "ingressOnly" if mode["arg0"] & 2 else "buildersOnly" if mode["arg0"] & 4 else "full"
            subgroup = "maintenance" if mode["arg0"] & 8 else "fast_attempt_fallback" if (attempt or k[24] or k[41]) and mode_name == "full" else "generic_mix" if jobs["arg1"] else "other"
            cohort.append(dict(tx=tx,whole=whole,phase=phase,extra=k[24],queue_maintenance=k[41],eligibility_calls=k[42],freeze_children=freeze_children,nested={n:k[n] for n in (22,23)},mode=mode_name,subgroup=subgroup,flags=mode["arg0"],builder_jobs=mode["arg1"],jobs=jobs,shape=shape,scheduled=scheduled,maintenance=maintenance,eligibility=eligibility,points=points,journal_key=key,journal=journal,callback=callback,upper=upper))
        except ValueError as error:
            reason = str(error)
        if reason:
            rejected[reason] += 1
            rejected_rows.append({"tx":tx,"reason":reason})
    require(cohort, "no complete common intersection; report cannot attribute different cohorts")
    report = build_report(run,evidence,rows,journals,header,footer,native,t0,t1,cohort,rejected,rejected_rows,journal_issues,journal_jobs)
    natural = {tx:[r for r in items if r["kind"] == 1] for tx,items in bytx.items()}
    natural = {tx:items for tx,items in natural.items() if items}
    eligible = {tx for tx,items in natural.items() if len(items)==1 and t0 <= items[0]["wallBegin"] <= items[0]["wallEnd"] < t1}
    matched = {x["tx"] for x in cohort}
    require(matched <= eligible and len(natural)==len(matched)+sum(rejected.values()),"complete_cohort_accounting")
    report["global_capture_complete"] = True
    report["global_successful_admission_exact_bridges"] = global_bridges
    report["actual_eligibility_calls_all_transactions"] = {tx:[{"allowPendingMaintenance":r["arg0"],"reason":r["arg1"],"base_revision":r["revision"],"wall_ns":r["wallBegin"]} for r in items if r["kind"] == 42] for tx,items in bytx.items() if any(r["kind"] == 42 for r in items)}
    report["cohort_accounting"] = {"retained_natural_whole_transactions":len(natural),"eligibleWithinWindow":len(eligible),"completeMatchedSet":len(matched),"eligibleWithinWindow_ids":sorted(eligible),"eligibleWithinWindow_excluded":len(eligible-matched),"eligibleWithinWindow_exclusion_reasons":dict(Counter(x["reason"] for x in rejected_rows if x["tx"] in eligible)),"all_natural_Whole_exclusion_reasons":dict(rejected),"no_natural_Whole_transactions":sorted(tx for tx in bytx if tx not in natural),"raw_rows_by_kind":dict(Counter(r["kind"] for r in rows))}
    report["clock_analysis"] = "UNAVAILABLE until separately authorized actual-run audit; no prior-run rate or step facts copied. No CPU/MONO percentage."
    return report


def build_report(run,evidence,rows,journals,header,footer,native,t0,t1,cohort,rejected,rejected_rows,journal_issues,journal_jobs):
    def group_summary(members):
        whole_cpu = sum(duration(x["whole"]) for x in members)
        phases, mono_phases = {}, {}
        for n in (*TOP,24,41):
            values = [duration(r) for x in members for r in (x["extra"] if n == 24 else x["queue_maintenance"] if n == 41 else [x["phase"][n]])]
            source_rows = [r for x in members for r in (x["extra"] if n == 24 else x["queue_maintenance"] if n == 41 else [x["phase"][n]])]
            mono_phases[str(n)] = summary([duration(r,"wall") for r in source_rows])
            phases[str(n)] = summary(values)
            phases[str(n)]["share_of_same_cohort_whole_cpu"] = sum(values)/whole_cpu if whole_cpu else None
        phases_sum = sum(v["sum_ns"] for v in phases.values())
        nested = {"9/Core22":summary([duration(r) for x in members for r in x["nested"][22] if inside(r,x["phase"][9])]),"9/Meta23":summary([duration(r) for x in members for r in x["nested"][23]]),"41/Core22":summary([duration(r) for x in members for r in x["nested"][22] if x["queue_maintenance"] and inside(r,x["queue_maintenance"][0])])}
        parent8_cpu = sum(duration(x["phase"][8]) for x in members)
        nested8 = {str(n):{"thread_cpu":summary([duration(x["freeze_children"][n]) for x in members]),"MONO":summary([duration(x["freeze_children"][n],"wall") for x in members]),"share_of_same_cohort_stage8_CPU":sum(duration(x["freeze_children"][n]) for x in members)/parent8_cpu if parent8_cpu else None} for n in (43,44,45)}
        nested8_sum = sum(value["thread_cpu"]["sum_ns"] for value in nested8.values())
        sizes = {name:sum(x["points"][kind][arg] for x in members) for name,kind,arg in (
            ("retained_core_bytes",20,"arg0"),("current_meta_bytes",20,"arg1"),
            ("mutation_count",21,"arg0"),("frame_payload_bytes",21,"arg1"),
            ("written_core_bytes",25,"arg0"),("written_meta_bytes",25,"arg1"))}
        return {"count":len(members),"transaction_ids":[x["tx"] for x in members],
                "whole_thread_cpu":summary([duration(x["whole"]) for x in members]),
                "whole_mono":summary([duration(x["whole"],"wall") for x in members]),
                "top_disjoint_thread_cpu":phases,"top_disjoint_MONO_independent":mono_phases,"top_cpu_sum_ns":phases_sum,
                "whole_unattributed_cpu_ns":whole_cpu-phases_sum,
                "nested_in9_or41_only_not_added":nested,"nested_in8_only_not_added":nested8,"stage8_children_CPU_sum_ns":nested8_sum,"stage8_CPU_residual_ns":parent8_cpu-nested8_sum,"byte_totals":sizes,
                "eligibility_reasons":dict(Counter(x["eligibility"]["arg0"] for x in members)),
                "actual_eligibility_call_allow_reason_counts":dict(Counter(str((r["arg0"],r["arg1"])) for x in members for r in x["eligibility_calls"])),
                "structural_bitmasks":dict(Counter(x["eligibility"]["arg1"] for x in members)),
                "job_totals":{"ingress":sum(x["jobs"]["arg0"] for x in members),"generic":sum(x["jobs"]["arg1"] for x in members),"builder":sum(x["builder_jobs"] for x in members),"actual":sum(x["shape"]["arg0"] for x in members),"directory_commands":sum(x["shape"]["arg1"] for x in members)},
                "maintenance_requested_committed_pairs":dict(Counter(str((x["maintenance"]["arg0"],x["maintenance"]["arg1"])) for x in members))}
    groups = {"all":group_summary(cohort)}
    for name in ("full","ingressOnly","buildersOnly","queueLocalMaintenance"):
        groups[name] = group_summary([x for x in cohort if x["mode"] == name])
    for name in ("maintenance","fast_attempt_fallback","generic_mix","other"):
        groups["reason/"+name] = group_summary([x for x in cohort if x["subgroup"] == name])
    for mode in ("full","ingressOnly","buildersOnly","queueLocalMaintenance"):
        for subgroup in ("maintenance","fast_attempt_fallback","generic_mix","other"):
            members = [x for x in cohort if x["mode"] == mode and x["subgroup"] == subgroup]
            if members:
                groups[mode+"/"+subgroup] = group_summary(members)
    groups["facet/actual_attempt_fallback"] = group_summary([x for x in cohort if x["mode"] == "full" and (x["extra"] or x["queue_maintenance"])])
    groups["facet/generic_present"] = group_summary([x for x in cohort if x["jobs"]["arg1"]])
    groups["facet/maintenance_required"] = group_summary([x for x in cohort if x["flags"] & 8])
    total_cpu = groups["all"]["whole_thread_cpu"]["sum_ns"]
    for name, group in groups.items():
        group["share_of_common_cohort_whole_cpu"] = group["whole_thread_cpu"]["sum_ns"] / total_cpu if total_cpu else None
    # Journal32/33/34/35/39 are disk processing spans. 31/36 have no
    # CPU values;37 includes AH callback/successor pump and is separate.
    journal = {}
    for n in (31,32,33,34,35,36,37,39):
        items = [r for x in cohort for r in x["journal"]["kinds"][n]]
        journal[str(n)] = {"mono":summary([duration(r,"wall") for r in items])}
        if n not in (31,36):
            journal[str(n)]["thread_cpu"] = summary([duration(r) for r in items])
    chain_names = ("sync_end_to_before_post","before_post_to_posted_entry","posted_entry_to_AH_callback_entry","AH_callback_entry_to_canonical_scheduling_upper")
    chain = {name:[] for name in chain_names}
    transactions = []
    for x in cohort:
        j = x["journal"]["kinds"]
        # Preserve every exact join key and timestamp. No TID-based generation
        # inference or cross-transaction adjacency is used for this chain.
        times = [j[34][0]["wallEnd"],j[36][0]["wallBegin"],j[36][0]["wallEnd"],x["callback"]["wallBegin"],x["upper"]["wallBegin"]]
        require(times == sorted(times), "same-transaction canonical chain reversed")
        for i,name in enumerate(chain_names):
            chain[name].append(times[i+1]-times[i])
        transactions.append({"tx":x["tx"],"base_revision":x["whole"]["revision"],
            "final_revision":x["points"][14]["revision"],"journal":x["journal_key"][0],"job":x["journal_key"][1],
            "directory":journals[x["journal_key"][0]]["directory"],"api":x["points"][14]["arg0"],
            "mode":x["mode"],"mode_flags":x["flags"],"subgroup":x["subgroup"],"stage8_children":{str(n):{"base_revision":row["revision"],"pid":row["pid"],"tid":row["tid"],"MONO_begin_end":[row["wallBegin"],row["wallEnd"]],"CPU_begin_end":[row["cpuBegin"],row["cpuEnd"]]} for n,row in x["freeze_children"].items()},
            "nested_context_count_in_whole":x["whole"]["arg1"],"actual_eligibility_calls":[{"allowPendingMaintenance":r["arg0"],"reason":r["arg1"],"wall_ns":r["wallBegin"]} for r in x["eligibility_calls"]],"actual_draft24_count":len(x["extra"]),"actual_queue41_count":len(x["queue_maintenance"]),"ingress_jobs":x["jobs"]["arg0"],"generic_jobs":x["jobs"]["arg1"],"builder_jobs":x["builder_jobs"],
            "actual_jobs":x["shape"]["arg0"],"directory_commands":x["shape"]["arg1"],
            "scheduled":x["scheduled"]["arg0"],"blocked":x["scheduled"]["arg1"],
            "eligibility_reason":x["eligibility"]["arg0"],"structural_bits":x["eligibility"]["arg1"],
            "whole_mono_begin_end":[x["whole"]["wallBegin"],x["whole"]["wallEnd"]],
            "canonical_chain_mono_ns":times,
            "bytes":{"retained_core":x["points"][20]["arg0"],"current_meta":x["points"][20]["arg1"],"written_core":x["points"][25]["arg0"],"written_meta":x["points"][25]["arg1"],"mutation_count":x["points"][21]["arg0"],"frame_payload":x["points"][21]["arg1"]}})
    generation = {}
    for jid,registration in journals.items():
        members = [x for x in cohort if x["journal_key"][0] == jid]
        jobs = [v for (instance,_),v in journal_jobs.items() if instance == jid]
        job_txs = {v["enqueue"]["transaction"] for v in jobs}
        stores = [r for r in rows if r["kind"] == 14 and r["arg0"] == registration["api"] and r["transaction"] in job_txs]
        generation[str(jid)] = {**registration,"successful_enqueues":len(jobs),"common_cohort_count":len(members),
                               "bootstrap_transactions":sorted({r["transaction"] for r in stores if r["arg1"] & 2}),
                               "nonbootstrap_transactions":sorted({r["transaction"] for r in stores if not r["arg1"] & 2})}
    return {"status":"OFFLINE_SCHEMA3_STRICT_COMMON_COHORT_DIAGNOSTIC", "formal_slo":False,
        "source_commit":SOURCE,"helper_sha256":HELPER,"run":str(run),
        "inputs":{name:sha(run/name) for name in ("evidence.json","native.log","trace.stderr.log")},
        "analyzer_sha256":sha(__file__),"schema":3,"raw_field_count":15,
        "trace_validity":{"header":header,"footer":footer,"rows":len(rows),"all_journals_closed":True,
            "helper_barrier_hook":"UNAVAILABLE","original_external_barriers":{k:native[k] for k in ("OWNERS_BARRIER","PHYSICAL_BARRIER")}},
        "original_window_MONOTONIC_ns":[t0,t1],"common_cohort_count":len(cohort),
        "common_transaction_ids":[x["tx"] for x in cohort],"groups":groups,
        "excluded_natural_wholes":{"reason_counts":dict(rejected),"transactions":rejected_rows},
        "journal_error_or_partial_jobs":journal_issues,"journal_generations":generation,
        "same_cohort_journal_stages":journal,"same_cohort_canonical_chain_gaps_MONO_only":{k:summary(v) for k,v in chain.items()},
        "transactions":transactions,
        "original_native_gates_met":evidence.get("native_original_gates_met"),
        "limitations":["Private instrumentation overhead unmeasured; this report is not SLO acceptance.",
            "Whole is natural transact scope, including cleanup and same-tx admit; no arbitrary arg1==0 filter.",
            "Nested43/44/45 are disjoint details inside stage8; never add them again to Whole or top totals. Stage8 residual retains map assignment, lifecycle, retirement, proofs, validateFrozen and unclassified cleanup.",
            "Top5..10 and actual24/41 are disjoint CPU components;Core22 is nested in9 or41, Meta23 only9, and none are added twice.",
            "31/36 are MONO waiting, not CPU.37 includes AH callback and successor pump and is not added to AH Whole/11/15 CPU.",
            "Kind16 is after canonical scheduling upper point, not a redefinition of the original final durable ACK metric.",
            "Frame payload includes mutation framing (4 + sum(9+key+value)); retained Core is not necessarily written Core.",
            "Excluded early/error/partial/out-of-window transactions are listed separately; every phase share uses exactly common_transaction_ids. Mode groups partition this common set; facet groups overlap and must not be summed."]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute",action="store_true",help="Only after explicit Root offline grant")
    parser.add_argument("--run",type=Path)
    parser.add_argument("--output",type=Path)
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps({"state":"SOURCE_ONLY_NOT_RUN","schema":3,"rows_bound":CAPACITY,
            "future_argv":"python3 analyzer.py --execute --run TERMINAL_RUN --output UNIQUE/common-cohort-report.json"}))
        return
    require(args.run is not None and args.output is not None,"--run and --output required")
    run = args.run.resolve()
    require(not args.output.exists(),"refuse to overwrite earlier analysis")
    profile = Path(__file__).resolve().parent
    require(sha(profile/"schema.json") == SCHEMA_SHA and sha(profile/"trace.h") == TRACE_HEADER_SHA,"frozen_schema3_header_contract_changed")
    schema = json.loads((profile/"schema.json").read_text())
    require(schema["schema"] == 3 and schema["tag"] == TAG and schema["row_fields"] == 15 and schema["numeric_fields"] == 13 and schema["row_capacity"] == CAPACITY and schema["static_memory_bound_bytes"] == 67108864 and schema["freeze_subphase_contract"]["parent_kind"] == 8 and schema["freeze_subphase_contract"]["children"] == [43,44,45],"frozen_schema3_contract_mismatch")
    plan = json.loads((profile/"plan.json").read_text())
    require(plan["source_commit"] == SOURCE and plan["helper_source_sha256"] == HELPER,"profile/helper provenance mismatch")
    frozen_paths = [profile/n for n in ("schema.json","trace.h","instrumentation.patch","source-manifest.json","plan.json")]
    frozen_before = {str(path):sha(path) for path in frozen_paths}
    evidence_before = sha(run/"evidence.json")
    report = analyze(run)
    require({str(path):sha(path) for path in frozen_paths} == frozen_before and sha(run/"evidence.json") == evidence_before,"profile/evidence changed during analysis")
    report["frozen_profile_pins"] = frozen_before
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x") as output:
        json.dump(report,output,indent=2)
        output.write("\n")
    print(json.dumps({"report":str(args.output.resolve()),"sha256":sha(args.output),"common_count":report["common_cohort_count"]}))


if __name__ == "__main__":
    main()

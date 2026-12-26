"""Offline numeric-only parser for the closed private diagnostic stderr."""
from pathlib import Path
import argparse, collections, hashlib, json, math

def summary(values):
    values = sorted(values)
    if not values:
        return {"count": 0, "p50": None, "p99": None, "max": None}
    return {"count": len(values), "p50": values[(len(values)-1)//2],
            "p99": values[max(0, math.ceil(len(values)*.99)-1)], "max": values[-1]}

def coordinator_analysis(events, requests, coverage, block_reasons):
    """Join only observed real generations; never turn candidate facts into ACKs."""
    by_revision = collections.defaultdict(lambda: collections.defaultdict(list))
    room_observations = collections.defaultdict(list)
    tokens = collections.defaultdict(list)
    for phase, stamp, ident, first, second in events:
        if ident == 0 and phase in {"AuthorityBuild", "AuthoritySubmit", "AuthorityPublished"}:
            by_revision[first][phase].append(stamp)
        if phase in {"CoIdentity", "CoEligible", "CoBlock"}:
            room_observations[ident].append((phase, stamp, first, second))
        elif phase.startswith("Co"):
            tokens[(ident, first)].append((phase, stamp, second))
    published = {}
    cutoffs = {}
    for revision, values in by_revision.items():
        if len(values["AuthoritySubmit"]) != 1 or len(values["AuthorityPublished"]) != 1:
            continue
        submit = values["AuthoritySubmit"][0]
        starts = [x for x in values["AuthorityBuild"] if x <= submit]
        if starts:
            published[revision] = (max(starts), submit, values["AuthorityPublished"][0])
    for phase, stamp, room, revision, logical in events:
        if phase == "GeneratedCutoff" and logical == 1 and revision in published:
            begin, submit, canonical = published[revision]
            if begin <= stamp <= submit:
                if room in cutoffs and cutoffs[room] != (revision, canonical):
                    raise ValueError("ambiguous original first-cutoff publication")
                cutoffs[room] = (revision, canonical)
    def span(end, begin):
        return None if end is None or begin is None or end < begin else (end-begin)/1e6
    generations = []
    for (room, token), items in sorted(tokens.items()):
        by = collections.defaultdict(list)
        for phase, stamp, value in items:
            by[phase].append((stamp, value))
        def first(name):
            return by[name][0][0] if by[name] else None
        row = {"room_id": room, "token": token,
               "incarnation": by["CoPickIncarnation"][0][1] if by["CoPickIncarnation"] else None,
               "owner_epoch": by["CoPickEpoch"][0][1] if by["CoPickEpoch"] else None,
               "pick_source_revision": by["CoPick"][0][1] if by["CoPick"] else None,
               "first_cutoff_revision": cutoffs.get(room, (None,None))[0],
               "first_cutoff_to_pick_ms": span(first("CoPick"), cutoffs.get(room, (None,None))[1]),
               "action_queue_to_submit_ms": span(first("CoActionSubmit"), first("CoActionQueued")),
               "submit_to_first_build_ms": span(first("CoActionBuild"), first("CoActionSubmit")),
               "authority_callback_to_owner_ms": span(first("CoOwnerComplete"), first("CoAuthorityResult")),
               "original_action_deadline_ns": by["CoActionDeadline"][0][1] if by["CoActionDeadline"] else None,
               "submitted_deadline_ns": by["CoActionSubmit"][0][1] if by["CoActionSubmit"] else None,
               "proposal_images":by["CoProposalImage"], "proposal_shapes":by["CoProposalShape"],
               "proposal_capture_bytes":by["CoProposalCaptureBytes"],
               "build_results": by["CoActionBuild"], "build_source_revisions": by["CoActionBuildRevision"],
               "authority_results": by["CoAuthorityResult"],
               "authority_accepted": by["CoAuthorityAccepted"], "authority_statuses": by["CoAuthorityStatus"],
               "owner_results": by["CoOwnerComplete"], "owner_statuses": by["CoOwnerStatus"],
               "rpc": {}, "events": items}
        for method, label in [(1,"Activate"),(2,"Execute")]:
            rpc = {}
            for phase in ["CoRpcCall","CoRpcAdmission","CoRpcReceived","CoRpcOwnerDelivery"]:
                hits = [(t,v) for t,v in by[phase]
                        if (v if phase=="CoRpcCall" else v>>32)==method]
                rpc[phase] = [(t, None if phase=="CoRpcCall" else v & 0xffffffff) for t,v in hits]
            def stamp(name):
                return rpc[name][0][0] if len(rpc[name])==1 else None
            admitted = (len(rpc["CoRpcAdmission"])==1 and rpc["CoRpcAdmission"][0][1]==0)
            received = (len(rpc["CoRpcReceived"])==1)
            rpc["api_admitted"] = admitted
            rpc["api_call_to_original_callback_ms"] = (
                span(stamp("CoRpcReceived"),stamp("CoRpcCall")) if admitted and received else None)
            rpc["callback_to_owner_delivery_ms"] = (
                span(stamp("CoRpcOwnerDelivery"),stamp("CoRpcReceived")) if received else None)
            rpc["completion_scope"] = (
                "original callback of API-admitted RPC; includes transport and Worker" if admitted
                else "not proven admitted: synthetic/unknown callback is not Worker RTT")
            row["rpc"][label] = rpc
        success_revisions = [rev for _,rev in by["CoAuthorityResult"]
                             if rev in published and any(v for _,v in by["CoAuthorityAccepted"])]
        row["canonical_apply_revision"] = min(success_revisions) if success_revisions else None
        row["canonical_apply_ns"] = (published[row["canonical_apply_revision"]][2]
                                     if row["canonical_apply_revision"] is not None else None)
        row["first_cutoff_to_canonical_apply_ms"] = span(row["canonical_apply_ns"], cutoffs.get(room,(None,None))[1])
        generations.append(row)
    by_room = collections.defaultdict(list)
    for g in generations:
        by_room[g["room_id"]].append(g)
    failed = [r for r in requests if r["kind"]==56 and r["failed_rpc_status"] is not None and r["room_id"]]
    slow = sorted([r for r in requests if r["kind"]==56 and r["failed_rpc_status"] is None and
                   r["room_id"] and r["total_ms"] is not None],key=lambda r:r["total_ms"],reverse=True)
    targets = []
    for row in failed + slow:
        if row["room_id"] not in targets:
            targets.append(row["room_id"])
        if row not in failed and len([x for x in targets if x not in {r["room_id"] for r in failed}])>=12:
            break
    target_rows = []
    for room in targets:
        queries = [r for r in requests if r["room_id"]==room and r["kind"]==56]
        success = [g for g in by_room[room] if g["canonical_apply_ns"] is not None]
        first_apply = min([g["canonical_apply_ns"] for g in success], default=None)
        query_rows = []
        for r in queries:
            query_rows.append({"job_id":r["id"],"original_deadline_ns":r["original_deadline_ns"],
                              "query_total_ms":r["total_ms"],"rpc_failure":r["failed_rpc_status"],
                              "query_deferred":r["query_deferred"],"query_unblocked":r["query_unblocked"],
                              "first_apply_before_original_deadline":(
                                  first_apply<=r["original_deadline_ns"] if first_apply is not None else None),
                              "first_apply_after_deadline_ms":(
                                  (first_apply-r["original_deadline_ns"])/1e6 if first_apply is not None else None)})
        target_rows.append({"room_id":room,"selection":"failed" if any(r["failed_rpc_status"] is not None for r in queries)
                            else "slowest successful distinct RoomStatus",
                            "observations":room_observations[room],"first_cutoff":cutoffs.get(room),
                            "requests":query_rows,"generations":by_room[room]})
    all_stats = {key:summary([g[key] for g in generations if g[key] is not None])
                 for key in ["first_cutoff_to_pick_ms","action_queue_to_submit_ms",
                             "submit_to_first_build_ms","authority_callback_to_owner_ms",
                             "first_cutoff_to_canonical_apply_ms"]}
    for method in ["Activate","Execute"]:
        for key in ["api_call_to_original_callback_ms","callback_to_owner_delivery_ms"]:
            all_stats[method+"_"+key] = summary([g["rpc"][method][key] for g in generations
                                                 if g["rpc"][method][key] is not None])
    return {"coverage":{"used_slots":coverage[0],"drops":coverage[1],
                        "suppressed_repeated_blocks":coverage[2],"complete":coverage[1]==0},
            "generation_count":len(generations),"first_cutoff_room_count":len(cutoffs),
            "block_reasons":block_reasons,"interval_ms":all_stats,"targets":target_rows,
            "limitations":["Repeated credit blocks are first-occurrence deduplicated, not occupation durations.",
                           "RPC call timestamps bracket the real typed API, not final-byte TCP sends or isolated Worker CPU.",
                           "A false per-action build is never a successful projection; only verified matching publication is used.",
                           "Missing generations remain unknown; coverage drops or arena overflow prohibit complete attribution.",
                           "No new deadlines, retries, owner grants, clocks or capacities. Private diagnostic is not formal acceptance."]}

def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--log", required=True, type=Path)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    schema_path = Path(__file__).with_name("schema.json")
    schema = json.loads(schema_path.read_text())
    size = args.log.stat().st_size
    if size > 64 * 1024 * 1024:
        raise ValueError("closed diagnostic log exceeds 64MiB parser bound")
    raw = args.log.read_bytes()
    if len(raw) != size:
        raise ValueError("log changed during offline read")
    names = {v: k for k, v in schema["phase_ids"].items()}
    rows, ends, coends = {}, [], []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if line.startswith("day35_co_coverage_end "):
            fields = line.split()
            if len(fields) != 4:
                raise ValueError("invalid Coordinator coverage footer")
            coends.append(tuple(map(int, fields[1:])))
        elif line.startswith("day35_match_stage_end "):
            fields = line.split()
            if len(fields) != 3:
                raise ValueError("invalid trace end")
            ends.append(tuple(map(int, fields[1:])))
        elif line.startswith("day35_match_stage "):
            fields = line.split()
            if len(fields) != 7:
                raise ValueError("invalid numeric trace row")
            index, phase, stamp, ident, first, second = map(int, fields[1:])
            if (index in rows or not 0 <= index < schema["capacity"] or
                    phase not in names or stamp <= 0 or min(ident, first, second) < 0):
                raise ValueError("duplicate or out-of-bound numeric row")
            rows[index] = (names[phase], stamp, ident, first, second)
    if len(ends) != 1 or ends[0][1] != schema["capacity"]:
        raise ValueError("missing or ambiguous complete trace end")
    if len(coends) != 1 or min(coends[0]) < 0 or coends[0][0] > 4096:
        raise ValueError("missing/invalid Coordinator coverage footer")
    count = ends[0][0]
    if count > schema["capacity"] or set(rows) != set(range(count)):
        raise ValueError("saturated or incomplete trace; no complete timing verdict")
    events = sorted(rows.values(), key=lambda row: row[1])
    requests = {}
    request_phases = {n for n in names.values()
                      if n.startswith(("Service", "Ready", "Query"))}
    request_phases -= {"ServicePollRuntime"}
    request_phases |= {"AuthorityEnqueue", "AuthorityPicked", "AuthorityExpired",
                       "AuthoritySubmit"}
    for phase, stamp, ident, first, second in events:
        if phase == "ServiceAdmitted":
            requests[ident] = {"id": ident, "events": []}
        if ident in requests and phase in request_phases:
            requests[ident]["events"].append((phase, stamp, first, second))
    invalid_intervals = []
    def delta(end, begin, label):
        if end is None or begin is None:
            return None
        if end < begin:
            invalid_intervals.append(label)
            return None
        return (end - begin) / 1e6
    request_rows = []
    for ident, item in requests.items():
        by = collections.defaultdict(list)
        for phase, stamp, first, second in item["events"]:
            by[phase].append((stamp, first, second))
        def first(name):
            return by[name][0][0] if by[name] else None
        terminal = (by["ServiceReply"] + by["ServiceFailure"])
        terminal = min(terminal)[0] if terminal else None
        row = {"id": ident, "kind": by["ServiceKind"][0][1] if by["ServiceKind"] else None,
               "original_deadline_ns": by["ServiceKind"][0][2] if by["ServiceKind"] else None,
               "admit_ns": first("ServiceAdmitted"), "terminal_ns": terminal,
               "failed_rpc_status": by["ServiceFailure"][0][1] if by["ServiceFailure"] else None,
               "room_id": by["ReadyReceipt"][0][1] if by["ReadyReceipt"] else
                          by["QueryFirstImage"][0][2] if by["QueryFirstImage"] else None,
               "queue_to_owner_ms": delta(first("ServiceTurn"), first("ServiceAdmitted"), "service_turn"),
               "total_ms": delta(terminal, first("ServiceAdmitted"), "service_total"),
               "ready_api_to_pick_ms": delta(first("AuthorityPicked"), first("ReadyIngressBegin"), "ready_pick"),
               "ready_commit_to_applied_ms": delta(first("ReadyApplied"), first("ReadyIngressCommitted"), "ready_applied"),
               "query_deferred": bool(by["QueryDeferred"]),
               "query_unblocked": bool(by["QueryUnblocked"]),
               "query_defer_to_unblock_ms": delta(first("QueryUnblocked"), first("QueryDeferred"), "query_unblock"),
               "query_defer_to_terminal_ms": delta(terminal, first("QueryDeferred"), "query_terminal"),
               "events": item["events"]}
        request_rows.append(row)
    revisions = collections.defaultdict(lambda: collections.defaultdict(list))
    revision_phases = {"AuthorityBuild", "AuthoritySubmit", "AuthorityCallback",
                       "AuthorityPublished", "AuthorityClass", "JournalBegin",
                       "JournalEncoded", "JournalWrote", "JournalSynced"}
    for phase, stamp, ident, first, second in events:
        if ident == 0 and phase in revision_phases:
            revisions[first][phase].append((stamp, second))
    revision_rows = []
    for revision, phases in sorted(revisions.items()):
        submits = phases["AuthoritySubmit"]
        publications = phases["AuthorityPublished"]
        if len(submits) != 1 or len(publications) != 1:
            continue
        submit, proof_bytes = submits[0]
        builds = [x[0] for x in phases["AuthorityBuild"] if x[0] <= submit]
        if not builds:
            continue
        row = {"revision": revision, "record_bytes": proof_bytes,
               "class_bits": phases["AuthorityClass"][-1][1] if phases["AuthorityClass"] else None,
               "prepare_attempts": len(builds)}
        stamps = {"build": max(builds), "submit": submit}
        for name in ["JournalBegin", "JournalEncoded", "JournalWrote",
                     "JournalSynced", "AuthorityCallback", "AuthorityPublished"]:
            if len(phases[name]) == 1:
                stamps[name] = phases[name][0][0]
        spans = [("owner_prepare_ms", "submit", "build"),
                 ("writer_queue_ms", "JournalBegin", "submit"),
                 ("journal_prepare_encode_ms", "JournalEncoded", "JournalBegin"),
                 ("write_and_checkpoint_ms", "JournalWrote", "JournalEncoded"),
                 ("fdatasync_ms", "JournalSynced", "JournalWrote"),
                 ("owner_callback_queue_ms", "AuthorityCallback", "JournalSynced"),
                 ("proof_and_publication_ms", "AuthorityPublished", "AuthorityCallback")]
        for label, end, begin in spans:
            row[label] = delta(stamps.get(end), stamps.get(begin), label)
        revision_rows.append(row)
    stats = {}
    for key in ["queue_to_owner_ms", "total_ms", "ready_api_to_pick_ms",
                "ready_commit_to_applied_ms", "query_defer_to_unblock_ms",
                "query_defer_to_terminal_ms"]:
        stats[key] = summary([r[key] for r in request_rows if r[key] is not None])
    revision_stats = {key: summary([r[key] for r in revision_rows if r.get(key) is not None])
                      for key in ["owner_prepare_ms", "writer_queue_ms",
                                  "journal_prepare_encode_ms", "write_and_checkpoint_ms",
                                  "fdatasync_ms", "owner_callback_queue_ms",
                                  "proof_and_publication_ms"]}
    runtimes = {name: summary([second / 1e6 for phase, _, _, _, second in events if phase == name])
                for name in ["ServicePollRuntime", "AuthorityPumpRuntime"]}
    result = {"scope": "closed private numeric diagnostic; never formal acceptance",
              "formalDay35": False, "log_sha256": hashlib.sha256(raw).hexdigest(),
              "schema_sha256": hashlib.sha256(schema_path.read_bytes()).hexdigest(),
              "events": count, "capacity": schema["capacity"],
              "co_first_cutoff": coordinator_analysis(events, request_rows, coends[0], schema["co_block_reasons"]),
              "invalid_intervals": invalid_intervals, "request_stats": stats,
              "revision_stats": revision_stats, "runtime_threshold_1ms": runtimes,
              "requests": request_rows, "revisions": revision_rows,
              "room_events_logical_or_ordinal_le4": [
                  r for r in events if r[0] in {"GeneratedCutoff", "GeneratedCutoffClock",
                                               "PreparedApply", "AutoAck", "AutoAckDue"}],
              "limitations": [schema["room_detail"], schema["runtime"], schema["proof"]]}
    with args.output.open("x") as output:
        json.dump(result, output, indent=2)
        output.write("\n")
    print(json.dumps({"output": str(args.output), "events": count,
                      "requests": len(request_rows), "published_revisions": len(revision_rows),
                      "invalid_intervals": len(invalid_intervals), "formalDay35": False}))

if __name__ == "__main__":
    main()

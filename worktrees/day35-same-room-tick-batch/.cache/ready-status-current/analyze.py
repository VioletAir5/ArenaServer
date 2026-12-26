"""Offline numeric-only parser for the closed private diagnostic stderr."""
from pathlib import Path
import argparse, collections, hashlib, json, math

def summary(values):
    values = sorted(values)
    if not values:
        return {"count": 0, "p50": None, "p99": None, "max": None}
    return {"count": len(values), "p50": values[(len(values)-1)//2],
            "p99": values[max(0, math.ceil(len(values)*.99)-1)], "max": values[-1]}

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
    rows, ends = {}, []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if line.startswith("day35_match_stage_end "):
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

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys

home = Path(sys.argv[1])
out = Path(sys.argv[2])
SECOND = 1_000_000_000
PERIOD_NS = 2 * SECOND
BUCKET = 50 * PERIOD_NS
COHORTS = 900
ACK = re.compile(r"event=room_tick room_id=(\d+) incarnation=(\d+) tick=(\d+).*?durable_ack_mono_ns=(\d+)")

def artifact(path):
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(block)
    return dict(path=str(path), sha256=sha.hexdigest())

def read(path):
    return json.loads(path.read_text())

def percentile(values, percent):
    ordered = sorted(values)
    return ordered[(len(ordered)*percent + 99)//100 - 1] if ordered else None

def measure(arm):
    directory = home / f"ab-{arm}"
    proof = read(directory / "verification.json")
    cleanup = read(directory / "fixture.json")
    assert cleanup["cluster_cleaned"] and cleanup.get("forced_kills") == 0
    assert len(cleanup["shutdowns"]) == 6 and proof["graceful"]
    assert sum(proof["result_counts"].values()) == COHORTS
    database = proof["persisted"]
    assert len(set(database.values())) == 1 and proof["result_counts"]["passed"] <= database["matches"] <= COHORTS
    client = directory / "client"
    cohorts_artifact = artifact(client / "cohorts.jsonl")
    assert cohorts_artifact["sha256"] == proof["cohorts_sha256"]
    summary = read(client / "summary.json")
    assert summary == proof["summary"] and artifact(client / "summary.json")["sha256"] == proof["summary_sha256"]
    manifest = read(client / "plan.json")
    assert manifest["sha256"] == summary["plan_sha256"]
    assert len(manifest["plan"]["arrivals"]) == COHORTS
    assert summary["admission_window_end_ns"]-summary["origin_ns"] == COHORTS*PERIOD_NS
    origin = summary["origin_ns"]
    with (client / "cohorts.jsonl").open() as stream:
        rows = sorted(map(json.loads, stream), key=lambda record: record["cohort"])
    assert len(rows) == COHORTS and all(row["cohort"]==i and row["due_ns"]==origin+i*PERIOD_NS for i,row in enumerate(rows))
    verdict = {row["cohort"]:row["state"] for row in rows}
    assert Counter(verdict.values()) == summary["states"]
    failure = defaultdict(Counter)
    rtt = defaultdict(lambda: defaultdict(list))
    outcomes = Counter()
    for row in rows:
        index = row["cohort"]
        trace = client / str(index) / "requests.jsonl"
        count = 0
        with trace.open() as stream:
            for line in stream:
                request = json.loads(line)
                count += 1
                status, phase = request["outcome"], request["phase"]
                outcomes[status] += 1
                if status != "ok":
                    failure[index][(phase,status,request["code"])] += 1
                stamp, recvd = request.get("send_started_ns"), request.get("reply_received_ns")
                if stamp is not None and recvd is not None:
                    assert recvd >= stamp
                    rtt[(stamp-origin)//BUCKET][phase].append(recvd-stamp)
        assert count == row["result"]["samples"]["rows"]
    assert outcomes == summary["request_outcomes"] and sum(outcomes.values()) == summary["physical_samples"]

    ack_log = directory / "fixture-logs/lobby-1.log"
    last = {}
    groups = defaultdict(Counter)
    gaps = defaultdict(list)
    total = 0
    with ack_log.open() as stream:
        for line in stream:
            if match := ACK.search(line):
                room, epoch, tick, stamp = map(int, match.groups())
                key = (stamp-origin)//BUCKET
                groups[key][stamp] += 1
                previous = last.get((room,epoch))
                if previous and tick == previous[0]+1 and stamp >= previous[1]:
                    gaps[key].append(stamp-previous[1])
                last[(room,epoch)] = (tick,stamp)
                total += 1
    assert total > 0
    slices = {}
    for i in range(COHORTS//50):
        slices[str(i*50)] = dict(
            passed=sum(verdict[row]=="passed" for row in range(i*50,i*50+50)),
            same_timestamp_acks=percentile(list(groups[i].values()),95),
            consecutive_ack_gap_p99_ns=percentile(gaps[i],99),
            input_rtt_p99_ns=percentile(rtt[i]["inputs"],99),
            status_rtt_p99_ns=percentile(rtt[i]["room_status"],99))
    return dict(verified=artifact(directory/"verification.json"), manifest=manifest["sha256"],
                binary_pin=proof["binary_pin"], source=proof["binary_source"],
                cohort_trace=cohorts_artifact, outcomes=dict(outcomes), database=database,
                successful_milestone_latency_ns=summary["successful_scenario_latency_ns"],
                measured_offered_cohorts_per_second=summary["measured_cohorts_per_second"],
                client_peak_rss_bytes=summary["client_peak_rss_bytes"],
                client_cpu_cores=summary["process_cpu_fraction_of_one_core"],
                hdr=proof["hdr_check"], elapsed_ns=summary["elapsed_ns"],
                ack_log=artifact(ack_log), ack_events=total,
                failures_by_cohort={int(i):[dict(phase=p,status=s,code=c,count=count)
                                          for (p,s,c),count in traces.items()]
                                    for i,traces in sorted(failure.items())},
                by_50_cohorts=slices), verdict

default, dstate = measure("default")
profiled, pstate = measure("profiled")
assert all(default[field] == profiled[field] for field in ("manifest","binary_pin","source"))
discordant = {
    "default_failed_profiled_passed":[i for i in range(COHORTS) if dstate[i]!="passed" and pstate[i]=="passed"],
    "default_passed_profiled_failed":[i for i in range(COHORTS) if dstate[i]=="passed" and pstate[i]!="passed"],
    "failed_both":[i for i in range(COHORTS) if dstate[i]!="passed" and pstate[i]!="passed"],
}
result = dict(default=default, profiled=profiled, discordant_cohorts=discordant,
              completed_by_arm={arm:sum(state=="passed" for state in values.values())
                                for arm,values in (("default",dstate),("profiled",pstate))},
              scope="One paired A/B of 900 normally offered journeys per arm; actual results and persistence verified.",
              limitations=["ACK-to-ACK gaps do not measure original due to durable ACK.",
                           "A single paired experiment does not establish repeatability.",
                           "Each scenario's full 10,000 successful sample requirement remains separate."])
with out.open("x") as stream:
    stream.write(json.dumps(result,indent=2)+"\n")
print(json.dumps({k:result[k] for k in ("completed_by_arm","discordant_cohorts","scope")}))

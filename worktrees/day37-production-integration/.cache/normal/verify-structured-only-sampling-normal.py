from argparse import Namespace
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time

source=Path(__file__).resolve().parents[2]
pg=source.parents[2]/".cache/postgresql14/root/usr"
build=source/".cache/release"
for folder in ("tests/lobby","tests/shared/logging"):
    sys.path.insert(0,str(source/folder))
from SupervisedProcessIntegrationTest import PlannedRestartAcceptance
from StructuredLogSchemaTest import validate_record
from JourneyProtocol import unsigned_field
from OnlinePresenceIntegrationTest import parse, scalar

out=Path(__file__).parent/("structured-only-sampling-normal-"+str(time.time_ns())+".json")
options=Namespace(repository_root=source, report=out, descriptor=build/"shared/generated/rpc.desc",
                  auth=build/"services/auth/ArenaAuth",lobby=build/"services/lobby/ArenaLobby",
                  gateway=build/"services/gateway/app/ArenaServer",room=build/"services/room/worker/ArenaRoom",
                  pg_bin=pg/"lib/postgresql/14/bin",pg_share=pg/"share/postgresql/14",pg_lib=pg/"lib/x86_64-linux-gnu")
pinned={x:hashlib.sha256(getattr(options,x).read_bytes()).hexdigest() for x in ("auth","lobby","gateway","room","descriptor")}
key=secrets.token_bytes(32)
with tempfile.TemporaryDirectory(prefix="arena37-") as d, socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as collector:
    path=str(Path(d)/"diag.sock")
    collector.bind(path)
    collector.settimeout(.1)
    records=[]
    errors=[]
    stop=threading.Event()
    def collect():
        while True:
            try:
                payload,_,flags,_=collector.recvmsg(4096)
                if flags&socket.MSG_TRUNC or len(records)>=40000:
                    if not errors:
                        errors.append("log datagram exceeded bounds")
                else:
                    records.append(payload)
            except TimeoutError:
                if stop.is_set():
                    return
    rejected_ids=[]
    class Stack(PlannedRestartAcceptance):
        def environment(self):
            return dict(super().environment(), ARENA_STRUCTURED_LOG_SOCKET=path,
                        ARENA_STRUCTURED_LOG_PLAYER_KEY=key.hex(),
                        ARENA_GATEWAY_ROOM_INPUT_LOG_AGGREGATE="1")
    stack=Stack(options)
    stack.secrets+=(key.hex(),)
    receiver=threading.Thread(target=collect)
    receiver.start()
    try:
        stack.validate_artifacts()
        stack.prepare_database()
        stack.start_supervisor()
        peer=stack.connect(False)
        grant=stack.grant(peer,account=b"alice")
        stack.secrets+=(grant["token"].decode(),)
        for _ in range(129):
            peer.room_snapshot(error=2001)
            rejected_ids.append(peer.request_id)
        assert peer.join(9001)["room"]==9001
        witness=peer.room_snapshot()
        assert peer.control(witness,42,1,1,0)[1]==1
        input_id=peer.request_id
        marker=880193
        assert scalar(parse(peer.rpc(12,unsigned_field(1,marker),13)),1)==marker
        ping_id=peer.request_id
        peer.close()
        stack.supervisor.terminate()
        assert stack.supervisor.wait(timeout=50)==0
        launches=stack.lifecycle_starts()
        assert len(launches)==6 and all(not Path("/proc",str(row["pid"])).exists() for row in launches)
        assert not any(row.get("event") in ("forced_kill","join_timeout","degraded","failure",
                                           "restart_budget_admitted") for row in stack.rows())
        assert stack.query("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                           "AND application_name='arena-storage'")[0][0]==0
        stack.report["passed"]=True
    finally:
        try:
            stack.close()
        finally:
            stop.set()
            receiver.join(3)
    assert not receiver.is_alive() and not errors
assert stack.report["passed"] and stack.report["cluster_cleaned"] and stack.report["forced_kills"]==0
assert stack.report["parent_fd_baseline"]==stack.report["parent_fd_final"]
stack.assert_no_secrets(b"".join(records).decode("utf-8"))
rows=[validate_record(raw) for raw in records]
by_service=Counter(r["service"] for r in rows)
assert set(by_service)=={"gateway","lobby","auth","storage","room"}
public_rows=[row for row in rows if row["event"]=="public_result"]
sampled=[row for row in public_rows if row["public_request_id"] in rejected_ids]
expected=[rejected_ids[index-1] for index in (1,64,128)]
assert [row["public_request_id"] for row in sampled]==expected
lobby_roots={(r["trace_id"],r["request_id"]) for r in rows if r["event"]=="rpc_result"
             and r["service"]=="lobby" and r["error_code"]==0}
for row in sampled:
    assert row["public_message_id"]==52 and row["public_error_code"]==2001
    assert row["error_name"]=="CONFLICT" and row["retryability"]=="explicit_only" and not row["retryable"]
    assert (row["trace_id"],row["request_id"]) in lobby_roots
pings=[row for row in public_rows if row["public_request_id"]==ping_id]
assert len(pings)==1 and pings[0]["public_message_id"]==12 and pings[0]["public_error_code"]==0
assert len({row["trace_id"] for row in public_rows})==len(public_rows)
input_rows=[row for row in public_rows if row["public_request_id"]==input_id]
assert len(input_rows)==1 and input_rows[0]["public_message_id"]==50 and input_rows[0]["public_error_code"]==0
written=Counter()
gateway_input_summaries=[]
legacy_gateway_request_lines=0
closes=Counter()
for log in stack.run_log_paths():
    if not log.name.endswith(".log"):
        continue
    text=log.read_text()
    if log.name.startswith("gateway-"):
        legacy_gateway_request_lines+=len(re.findall(r"event=request_(?:start|handler|end) ",text))
        for line in text.splitlines():
            if line.startswith('{"schema_version":1,"service":"gateway","event":"gateway_room_input_log_summary"'):
                gateway_input_summaries.append(json.loads(line))
    for svc,w,q,d,critical,sink in re.findall(
        r"structured_log_close service=(\w+) written=(\d+) pending=(\d+) dropped=(\d+) critical_pending=(\d+) sink_failures=(\d+)",text):
        assert (int(q),int(d),int(critical),int(sink))==(0,0,0,0)
        written[svc]+=int(w)
        closes[svc]+=1
assert written==by_service and sum(closes.values())==6
assert legacy_gateway_request_lines==0 and len(gateway_input_summaries)==1
summary=gateway_input_summaries[0]
assert summary["started"]==summary["ended"]==summary["handler_events"]==summary["replied"]["0"]==1
assert summary["pending"]==summary["retained_pairs"]==summary["log_failures"]==0
assert summary["suppressed_pairs"]==1 and summary["drained"]
assert all(hashlib.sha256(getattr(options,x).read_bytes()).hexdigest()==digest for x,digest in pinned.items())
result={
 "commit":subprocess.check_output(["git","rev-parse","HEAD"],cwd=source,text=True).strip(),
 "artifacts":pinned,"fixture":"one ordinary signed-in TCP client, six production processes, private PostgreSQL",
 "public_operation":"RoomSnapshot without room membership","public_error_code":2001,
 "ordinary_business_errors":len(rejected_ids),"retained":len(sampled),"suppressed":len(rejected_ids)-len(sampled),
 "retained_ordinals":[rejected_ids.index(row["public_request_id"])+1 for row in sampled],
 "traced_to_lobby":len(sampled),"post_repeat_ping_ok":True,"records_valid":len(rows),
 "records_by_service":by_service,"close_records":closes,"sink_drop_or_pending":0,
 "verified_secret_matches":0,"cluster_cleaned":True,
 "legacy_gateway_request_lines":legacy_gateway_request_lines,"room_input_aggregates":summary}
out.write_text(json.dumps(result,indent=2)+"\n")
print(out)
print(json.dumps({k:v for k,v in result.items() if k!="artifacts"}))

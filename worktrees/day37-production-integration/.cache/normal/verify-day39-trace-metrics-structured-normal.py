from argparse import Namespace
import asyncio
from collections import Counter, defaultdict
import hashlib
import hmac
from http.client import HTTPConnection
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
from JourneyProtocol import Bot, unsigned_field
from OnlinePresenceIntegrationTest import parse, scalar
from shared.runtime.rpc import Client

out=Path(__file__).parent/("day39-trace-metrics-structured-normal-"+str(time.time_ns())+".json")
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
    direct_probe_roots=set()
    probe_origin=secrets.token_hex(16)
    public_requests={}
    class ObservedBot(Bot):
        def rpc(self, msg, payload, response_msg=None, error=None):
            reply=super().rpc(msg,payload,response_msg,error)
            assert self.request_id not in public_requests
            public_requests[self.request_id]=(msg,error or 0,"websocket" if self.ws else "tcp")
            return reply

    class Stack(PlannedRestartAcceptance):
        def run(self):
            self.validate_artifacts()
            self.prepare_database()
            initial_balances=self.balances()
            self.start_supervisor()
            roles = self.lifecycle_starts()
            assert len(roles) == 6
            for row in roles:
                configured = b"ARENA_TRACE_CONTEXT=1" in Path("/proc", str(row["pid"]), "environ").read_bytes().split(b"\0")
                assert configured == (row["role"] == "gateway")
            self.report["metrics_endpoints"] = 0
            for role in (*self.room_roles, "gateway", "lobby", "auth", "storage"):
                http = HTTPConnection("127.0.0.1", self.ports[role+"-health"], timeout=2)
                try:
                    http.request("GET", "/metrics")
                    response = http.getresponse()
                    raw = response.read(16385)
                    assert response.status == 200 and b"arena_rpc_server_duration_seconds_count" in raw
                    assert len(raw) <= 16384
                    self.assert_no_secrets(raw.decode())
                    self.report["metrics_endpoints"] += 1
                finally:
                    http.close()
            self.report["journey"]=self.unchanged_journey()
            self.report["settlement"]=self.actual_settlement()
            assert self.balances()=={p:initial_balances.get(p,0)+10 for p in (42,43)}
            assert self.query("SELECT count(*) FROM arena.outbox WHERE settlement_id=%s",(self.match,))[0][0]==1
            for peer in self.peers:
                peer.close()
            self.supervisor.terminate()
            assert self.supervisor.wait(timeout=50)==0
            launches=self.lifecycle_starts()
            assert len(launches)==6 and all(not Path("/proc",str(row["pid"])).exists() for row in launches)
            assert not any(row.get("event") in ("forced_kill","join_timeout","degraded","failure",
                                               "restart_budget_admitted") for row in self.rows())
            self.report["passed"]=True
        def connect(self, websocket=False):
            port=self.ports["gateway-ws" if websocket else "gateway"]
            peer=ObservedBot((port,websocket))
            peer.request_id=(len(self.peers)+1)*100000
            self.peers.append(peer)
            return peer

        def unchanged_journey(self):
            for role in self.room_roles:
                assert self.worker_id(role).startswith(role+":")
            for index,(is_ws,account) in enumerate(((False,b"alice"),(True,b"bob"))):
                peer=self.connect(is_ws)
                nonce=746+index
                assert scalar(parse(peer.rpc(12,unsigned_field(1,nonce),13)),1)==nonce
                self.grant(peer,account=account)
                room=9001+index
                assert peer.join(room)["room"]==room
                assert peer.room_snapshot()["room"]==room
                assert peer.query()["room"]==room
                assert peer.leave()["room"]==0
                ticket=scalar(peer.match_join(300+index),2)
                cancelled=parse(scalar(parse(peer.rpc(42,unsigned_field(1,ticket),43)),1))
                assert scalar(cancelled,4)==4
                peer.close()
            result=super().unchanged_journey()
            assert scalar(self.bob.match_status(self.bob_ticket),13)==self.room
            state=self.bob.status()
            assert state["match"]==self.match
            assert self.bob.control(state["snapshot"],43,1,-1,0)[1]==1
            return result

        def worker_id(self, role):
            root=len(direct_probe_roots)+1
            trace=f"trace-{probe_origin[:16]}-{probe_origin[16:]}-{root:016x}"
            direct_probe_roots.add((trace,root))
            async def check():
                worker=Client(self.protocol,"127.0.0.1",self.ports[role],max_inflight=1,
                              caller_service="lobby",target_service="room",service_token=self.room_token)
                payload=await worker.call("health.ready",b"",timeout=.5,correlation_id=trace)
                assert worker.inflight==0
                return self.protocol.message("arena.room.HealthReply").FromString(payload)
            reply=asyncio.run(check())
            assert reply.ready and reply.node_id==role and reply.worker_id.startswith(role+":")
            return reply.worker_id
        def environment(self):
            return dict(super().environment(),ARENA_STRUCTURED_LOG_SOCKET=path,
                        ARENA_STRUCTURED_LOG_PLAYER_KEY=key.hex(),
                        ARENA_TRACE_CONTEXT="1", ARENA_METRICS="1",
                        ARENA_LOBBY_INPUT_MUX_PORT=str(self.mux_port),
                        ARENA_LOBBY_INPUT_MUX_WINDOW="16",ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW="8")
    stack=Stack(options)
    with socket.socket() as pulse:
        pulse.bind(("127.0.0.1",0))
        stack.mux_port=pulse.getsockname()[1]
    assert stack.mux_port not in stack.ports.values()
    stack.secrets+=(key.hex(),)
    receiver=threading.Thread(target=collect)
    receiver.start()
    try:
        stack.run()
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
footprints=defaultdict(Counter)
hashes=defaultdict(set)
room_hops=defaultdict(Counter)
expected_hashes={hmac.new(key,b"arena-player-log-v1:"+player.to_bytes(8,"big"),hashlib.sha256).hexdigest()
                 for player in (42,43)}
for row in rows:
    if row["event"]!="rpc_result" or row["error_code"]!=0:
        continue
    service=row["service"]
    root=(row["trace_id"],row["request_id"])
    footprints[root][service]+=1
    if row["player_hash"]:
        assert row["player_hash"] in expected_hashes and service in {"auth","lobby"}
        hashes[root,service].add(row["player_hash"])
    if service in {"room","lobby"}:
        room_hops[(*root,row["rpc_request_id"])][service]+=1
login_roots=[root for root,seen in footprints.items() if set(seen)>={"gateway","lobby","auth","storage"} and hashes[root,"auth"]]
assert len(login_roots)>=2
assert all(len(hashes[root,"auth"])==1 and hashes[root,"auth"]==hashes[root,"lobby"] for root in login_roots)
observed_direct={key[:2] for key,seen in room_hops.items() if seen["room"] and key[:2] in direct_probe_roots}
assert observed_direct==direct_probe_roots
room_results=[seen for route,seen in room_hops.items() if seen["room"] and route[:2] not in direct_probe_roots]
joined=sum(seen["room"]==1 and seen["lobby"]>=1 for seen in room_results)
assert room_results and joined==len(room_results),(len(room_results),joined,Counter(tuple(sorted(seen.items())) for seen in room_results))
public_rows={}
coverage=defaultdict(Counter)
forwarded=0
local=0
for row in rows:
    if row["event"]!="public_result":
        continue
    request_id=row["public_request_id"]
    assert request_id not in public_rows
    public_rows[request_id]=row
    message,code,transport=public_requests[request_id]
    assert (message,code)==(row["public_message_id"],row["public_error_code"])
    assert row["rpc_request_id"]==0 and row["player_hash"] is None
    root=(row["trace_id"],row["request_id"])
    if message==12:
        assert not footprints[root]
        local+=1
    else:
        assert footprints[root]["lobby"]>=1,(message,row["error_code"],footprints[root])
        forwarded+=1
    coverage[transport][message]+=1
assert set(public_rows)==set(public_requests)
assert len({row["trace_id"] for row in public_rows.values()})==len(public_requests)
supported={10,12,20,30,32,40,42,44,50,52,54,56,58}
assert set(coverage)=={"tcp","websocket"} and all(set(v)==supported for v in coverage.values()),coverage
counters=Counter()
closes=Counter()
mux_admitted=0
for f in stack.run_log_paths():
    if not f.name.endswith(".log"):
        continue
    text=f.read_text()
    if f.name.startswith("gateway-"):
        assert not re.search(r"event=request_(?:start|handler|end) ",text)
    for svc,w,q,d,crit,sink in re.findall(
        r"structured_log_close service=(\w+) written=(\d+) pending=(\d+) dropped=(\d+) critical_pending=(\d+) sink_failures=(\d+)",text):
        assert (int(q),int(d),int(crit),int(sink))==(0,0,0,0)
        counters[svc]+=int(w)
        closes[svc]+=1
    for line in text.splitlines():
        if line.startswith('{"service":"lobby","event":"lobby_room_input_mux"'):
            mux_admitted+=json.loads(line)["accepted"]
assert counters==by_service and sum(closes.values())==6
assert mux_admitted>0
assert all(hashlib.sha256(getattr(options,x).read_bytes()).hexdigest()==digest for x,digest in pinned.items())
result={"commit":subprocess.check_output(["git","rev-parse","HEAD"],cwd=source,text=True).strip(),
        "artifacts":pinned,"planned_restarts":stack.report["planned_restarts"],
        "records_valid":len(rows),"records_by_service":by_service,
        "four_service_login_roots_with_matching_player_hash":len(login_roots),
        "public_results":len(public_rows),"public_requests":len(public_requests),
        "public_routes_by_transport":dict(coverage),"local_pings_without_remote_hop":local,
        "public_remote_roots_with_lobby_result":forwarded,
        "room_rpc_results":len(room_results),"room_rpc_results_joined":joined,
        "direct_test_probe_roots_verified":len(direct_probe_roots),"mux_accepted":mux_admitted,"close_records":closes,
        "sink_drop_or_pending":0,"verified_secret_matches":0,
        "postgres_settlement":stack.report["settlement"],"cluster_cleaned":True,
        "trace_flag_verified_gateway_only":True,"metrics_endpoints":stack.report["metrics_endpoints"]}
out.write_text(json.dumps(result,indent=2)+"\n")
print(out)
print(json.dumps({k:v for k,v in result.items() if k not in ("artifacts","planned_restarts")}))

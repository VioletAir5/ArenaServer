from argparse import Namespace
import asyncio
from collections import Counter, defaultdict
import hashlib
import hmac
from decimal import Decimal
from http.client import HTTPConnection
from urllib.parse import urlencode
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
build=source/".cache/day38-wal-stage-view"
for folder in ("tests/lobby","tests/shared/logging"):
    sys.path.insert(0,str(source/folder))
from SupervisedProcessIntegrationTest import PlannedRestartAcceptance
from StructuredLogSchemaTest import validate_record
from JourneyProtocol import Bot, unsigned_field
from OnlinePresenceIntegrationTest import parse, scalar
from shared.runtime.rpc import Client

out=Path(__file__).parent/("day38-wal-stage-diagnostic-"+str(time.time_ns())+".json")
options=Namespace(repository_root=source, report=out, descriptor=build/"shared/generated/rpc.desc",
                  auth=build/"services/auth/ArenaAuth",lobby=build/"services/lobby/ArenaLobby",
                  gateway=build/"services/gateway/app/ArenaServer",room=build/"services/room/worker/ArenaRoom",
                  pg_bin=pg/"lib/postgresql/14/bin",pg_share=pg/"share/postgresql/14",pg_lib=pg/"lib/x86_64-linux-gnu")
pinned={x:hashlib.sha256(getattr(options,x).read_bytes()).hexdigest() for x in ("auth","lobby","gateway","room","descriptor")}
prom_root=source.parent/"day38-service-metrics/.cache/day38-promtool/extracted/usr/bin"
sha=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
roles={'auth':'auth','gateway':'gateway','lobby':'lobby','room-a':'room','room-b':'room','storage':'storage'}
histograms={'arena_rpc_server_duration_seconds','arena_rpc_client_duration_seconds','arena_tick_durable_ack_lag_seconds'}
bounds=['0.001','0.005','0.01','0.025','0.05','0.1','0.2','0.5','1','2','5','10','+Inf']

def http(port,target):
    connection=HTTPConnection('127.0.0.1',port,timeout=2)
    try:
        connection.request('GET',target)
        response=connection.getresponse()
        data=response.read(65537)
        return response.status,response.getheader('Content-Type'),data
    finally:
        connection.close()

def parse_metrics(raw,service):
    samples={}
    types={}
    for line in raw.decode().splitlines():
        if line.startswith('# TYPE '):
            _,_,name,kind=line.split()
            assert name not in types
            types[name]=kind
            continue
        if not line or line.startswith('#'):
            continue
        match=re.fullmatch(r'([a-z_][a-z0-9_]*)[{]([^}]*)[}] ([0-9]+(?:[.][0-9]+)?)',line)
        assert match,line
        name,labels,value=match.groups()
        fields=dict(re.findall(r'([a-z_]+)="([^"]+)"',labels))
        assert len(fields)==len(labels.split(',')) and fields.get('service')==service
        valid={'service'}
        if name.endswith('_bucket'):
            valid.add('le')
        if name.endswith('_results_total'):
            valid.add('status')
        assert set(fields)==valid
        key=(name,fields.get('le',fields.get('status','')))
        assert key not in samples
        samples[key]=Decimal(value)
    for family in histograms:
        assert types[family]=='histogram'
        counts=[samples[family+'_bucket',edge] for edge in bounds]
        assert counts==sorted(counts)
        assert samples[family+'_count','']==counts[-1]
        assert samples[family+'_sum','']>=0
    for direction in ('server','client'):
        name='arena_rpc_'+direction
        outcomes=[samples[name+'_results_total',str(code)] for code in range(13)]
        assert sum(outcomes)==samples[name+'_duration_seconds_count','']
    assert samples['arena_metrics_saturated','']==samples['arena_metrics_invalid_samples_total','']==0
    for current,limit in [('arena_queue_depth','arena_queue_capacity'),('arena_workers_busy','arena_workers_capacity')]:
        if (current,'') in samples or (limit,'') in samples:
            assert 0<=samples[current,'']<=samples[limit,'']
    return samples

def scrape(stack,label):
    result={}
    for role,service in roles.items():
        status,content,raw=http(stack.ports[role+'-health'],'/metrics')
        assert status==200 and content=='text/plain; version=0.0.4; charset=utf-8'
        assert 0<len(raw)<=16384
        stack.assert_no_secrets(raw.decode())
        subprocess.run([str(prom_root/'promtool'),'check','metrics'],input=raw,check=True,timeout=12,
                       stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        body=out.parent/f'{out.stem}-{label}-{role}.prom'
        body.write_bytes(raw)
        result[role]=(parse_metrics(raw,service),len(raw),sha(body))
    return result

def get_api(port,path):
    status,_,body=http(port,path)
    if status!=200:
        raise ValueError('Prometheus API HTTP '+str(status))
    value=json.loads(body)
    assert value['status']=='success'
    return value['data']

def scrape_targets(port):
    query='/api/v1/query?'+urlencode({'query':'up{job="arena"}'})
    data=get_api(port,query)
    return [float(row['value'][1]) for row in data['result']]

def measured_journey(stack):
    initial=scrape(stack,"before")
    with tempfile.TemporaryDirectory(prefix="arena-prom-") as tmp:
        directory=Path(tmp)
        with socket.socket() as candidate:
            candidate.bind(("127.0.0.1",0))
            port=candidate.getsockname()[1]
        config=directory/"prometheus.json"
        config.write_text(json.dumps({
          "global":{"scrape_interval":"5s","evaluation_interval":"5s"},
          "rule_files":[str(source/"deploy/prometheus/arena.rules.yml")],
          "scrape_configs":[{"job_name":"arena","static_configs":[{"targets":
           [f"127.0.0.1:{stack.ports[role+'-health']}" for role in roles]}]}]}))
        with out.with_suffix(".prometheus.log").open("wb") as output:
            prometheus=subprocess.Popen([str(prom_root/"prometheus"),"--config.file="+str(config),
                 "--storage.tsdb.path="+str(directory/"data"),"--web.listen-address=127.0.0.1:"+str(port)],
                 stdout=output,stderr=subprocess.STDOUT)
            try:
                stack.until(lambda:prometheus.poll() is None and scrape_targets(port)==[1.0]*6,
                            "Prometheus scrapes all six healthy endpoints",15)
                stack.report["journey"]=stack.unchanged_journey()
                stack.report["settlement"]=stack.actual_settlement()
                final=scrape(stack,"after")
                assert scrape_targets(port)==[1.0]*6
                rule_groups=get_api(port,"/api/v1/rules")["groups"]
                assert len(rule_groups)==1 and len(rule_groups[0]["rules"])==5
                active=get_api(port,"/api/v1/alerts")["alerts"]
            finally:
                if prometheus.poll() is None:
                    prometheus.terminate()
                assert prometheus.wait(30)==0
    observations={}
    for role,(before,_,before_hash) in initial.items():
        after,bytes_read,after_hash=final[role]
        assert before.keys()==after.keys()
        counts={m:int(after[m+"_count",""]-before[m+"_count",""]) for m in sorted(histograms)}
        assert all(count>=0 for count in counts.values())
        observations[role]={"series":len(after),"payload_bytes":bytes_read,"before_sha256":before_hash,
                            "after_sha256":after_hash,"sample_deltas":counts}
    server_count="arena_rpc_server_duration_seconds"
    client_count="arena_rpc_client_duration_seconds"
    assert all(observations[role]["sample_deltas"][server_count]>0 for role in roles if role!="gateway")
    assert all(observations[role]["sample_deltas"][client_count]>0 for role in ("auth","gateway","lobby"))
    tick="arena_tick_durable_ack_lag_seconds"
    lag_bins={edge:int(final["lobby"][0][tick+"_bucket",edge]-initial["lobby"][0][tick+"_bucket",edge])
              for edge in bounds}
    assert lag_bins["+Inf"]==observations["lobby"]["sample_deltas"][tick] and lag_bins["+Inf"]>=480
    assert list(lag_bins.values())==sorted(lag_bins.values())
    upper=next(edge for edge in bounds if 100*lag_bins[edge]>=99*lag_bins["+Inf"])
    stack.report["metrics"]={"roles":observations,"total_series":sum(v["series"] for v in observations.values()),
                             "matched_fixed_labels":True,"successful_prometheus_targets":6,"rules_loaded":5,
                             "current_alert_states":[{"name":a["labels"]["alertname"],"state":a["state"]} for a in active],
                             "tick_ack_bins":lag_bins,"tick_ack_estimated_upper_p99_seconds":upper,
                             "tick_ack_threshold_met":100*lag_bins["0.01"]>=99*lag_bins["+Inf"],
                             "one_hour_runtime":False}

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
            measured_journey(self)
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
            return dict(super().environment(),ARENA_METRICS="1",ARENA_STRUCTURED_LOG_SOCKET=path,
                        ARENA_STRUCTURED_LOG_PLAYER_KEY=key.hex(),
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
def tick_stages(stack):
    initial=build/"build-evidence.json"
    pins=json.loads(initial.read_text())
    assert pins["alternate_lobby_sha256"]==pinned["lobby"]
    assert pins["original_lobby_sha256"]==sha(source/".cache/release/services/lobby/ArenaLobby")
    assert pins["source_commit"]==subprocess.check_output(["git","rev-parse","HEAD"],cwd=source,text=True).strip()
    match=stack.report["settlement"]["match"]
    room=(1<<63)|match
    rows=[]
    wal={}
    signals=("due","cut_build","cut_submit","cut_ack","apply_build","apply_submit","durable_ack")
    pattern=r"event=day38_tick_stage room_id=(\d+) incarnation=(\d+) ordinal=(\d+) "+r" ".join(name+r"=(\d+)" for name in signals)+r" cut_rev=(\d+) apply_rev=(\d+)"
    for file in stack.run_log_paths():
        if not file.name.startswith("lobby-"):
            continue
        document=file.read_text()
        for witness in re.finditer(r"event=day38_wal_stage revision=(\d+) start=(\d+) write=(\d+) sync=(\d+) done=(\d+)",document):
            revision,*when=map(int,witness.groups())
            assert revision not in wal and sorted(when)==when
            wal[revision]=when
        for row in re.finditer(pattern,document):
            room_id,incarnation,ordinal,*when,cut_rev,apply_rev=map(int,row.groups())
            if room_id==room:
                assert sorted(when)==when
                assert 0<cut_rev<apply_rev
                rows.append((incarnation,ordinal,when,cut_rev,apply_rev))
    assert len(rows)>=480 and len({(row[0],row[1]) for row in rows})==len(rows)
    labels=("due_to_cutoff_build","cutoff_build_to_journal_submit","cutoff_submit_to_ack",
            "cutoff_ack_to_apply_build","apply_build_to_journal_submit","apply_submit_to_final_ack")
    parts={name:[] for name in (*labels,"total")}
    dominant_late=Counter()
    wal_labels=("submit_to_writer","writer_preparation","write_all","fdatasync","sync_return_to_ack")
    wal_breakdown={stage+"_"+name:[] for stage in ("cutoff","apply") for name in wal_labels}
    wal_breakdown["both_fdatasync_combined"]=[]
    for _,_,when,cut_rev,apply_rev in rows:
        fsync=[]
        for stage,submit,revision,ack in (("cutoff",when[2],cut_rev,when[3]),
                                          ("apply",when[5],apply_rev,when[6])):
            times=[submit,*wal[revision],ack]
            assert sorted(times)==times
            for name,early,late in zip(wal_labels,times[:-1],times[1:],strict=True):
                wal_breakdown[stage+"_"+name].append(late-early)
            fsync.append(times[4]-times[3])
        wal_breakdown["both_fdatasync_combined"].append(sum(fsync))
        gaps=[later-earlier for earlier,later in zip(when,when[1:])]
        total=when[-1]-when[0]
        assert sum(gaps)==total
        if total>10000000:
            dominant_late[labels[max(range(len(gaps)),key=lambda i:gaps[i])]]+=1
        for name,value in zip(parts,(*gaps,total),strict=True):
            parts[name].append(value)
    def summary(values):
        values.sort()
        def percentile(p):
            return values[(p*len(values)+99)//100-1]
        return {"min_ns":values[0],"p50_ns":percentile(50),"p95_ns":percentile(95),
                "p99_ns":percentile(99),"max_ns":values[-1],"at_most_10ms":sum(x<=10000000 for x in values)}
    return {"instrumented_binary":True,"build":pins,"managed_room_samples":len(rows),
            "phases":{name:summary(values) for name,values in parts.items()},
            "actual_wal_revisions_matched":2*len(rows),
            "wal_phase_breakdown":{name:summary(values) for name,values in wal_breakdown.items()},
            "largest_component_on_late_ticks":dict(dominant_late)}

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
        "postgres_settlement":stack.report["settlement"],"metrics":stack.report["metrics"],"tick_stage_diagnostics":tick_stages(stack),"cluster_cleaned":True}
out.write_text(json.dumps(result,indent=2)+"\n")
print(out)
print(json.dumps({k:v for k,v in result.items() if k not in ("artifacts","planned_restarts")}))

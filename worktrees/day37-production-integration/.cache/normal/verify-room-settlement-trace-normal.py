from argparse import Namespace
import asyncio
from collections import Counter, defaultdict
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import socket
import struct
import subprocess
import zlib
from authority_meta_pb2 import Metadata
from lobby_state_pb2 import DirectoryRoom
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

def settlements_from_wal(path, match_id):
    blob=path.read_bytes()
    assert 16<=len(blob)<=64*1024*1024
    version=struct.unpack_from(">I",blob,8)[0]
    if blob[:8]==b"ARLOBBY1":
        assert version==1 and zlib.crc32(blob[:12])==struct.unpack_from(">I",blob,12)[0]
        offset, revision, checkpoint=16,0,0
    else:
        assert blob[:8]==b"ARLOBBY2" and version==2
        revision, checkpoint, header_crc=struct.unpack_from(">QII",blob,12)
        assert zlib.crc32(blob[:24])==header_crc
        offset=28
    values={}
    states=[]
    reservation=None
    route_versions=[]
    room_id=(1<<63)|match_id
    route_prefix=f"room-directory/room/{room_id}/".encode()
    while offset<len(blob):
        magic,length,current,payload_crc,header_crc=struct.unpack_from(">4sIQII",blob,offset)
        assert magic in (b"KVTX",b"KVSP",b"KVDS",b"KVMS")
        assert zlib.crc32(blob[offset:offset+20])==header_crc
        assert current==(revision if checkpoint else revision+1)
        offset+=24
        payload=blob[offset:offset+length]
        assert len(payload)==length and zlib.crc32(payload)==payload_crc
        offset+=length
        revision=current
        checkpoint=max(0,checkpoint-1)
        if magic==b"KVMS":
            payload=payload[:-4]
        count=struct.unpack_from(">I",payload)[0]
        assert 0<count<=65536
        cursor=4
        for _ in range(count):
            tag,key_length,value_length=struct.unpack_from(">BII",payload,cursor)
            assert tag<=2 and 0<key_length<=256
            cursor+=9
            name=payload[cursor:cursor+key_length]
            cursor+=key_length
            value=payload[cursor:cursor+value_length]
            assert len(value)==value_length
            cursor+=value_length
            if name!=b"authority/meta" and not name.startswith(route_prefix):
                continue
            if not tag:
                assert name.startswith(route_prefix) and name in values
                del values[name]
                continue
            if tag==2:
                previous,left,right=struct.unpack_from(">III",value)
                base=values[name]
                assert previous==len(base) and left+right<=previous
                value=base[:left]+value[12:]+base[previous-right:]
            values[name]=value
            if name.startswith(route_prefix):
                route=DirectoryRoom.FromString(value)
                assert route.room_id==room_id
                joined=(route.first_join_trace_id,route.second_join_trace_id)
                assert reservation is not None and joined==reservation[3] and route.incarnation==reservation[2]
                if not route_versions or route_versions[-1][1]!=route.owner_epoch:
                    route_versions.append((revision,route.owner_epoch))
                continue
            message=Metadata.FromString(value)
            for room in message.pending_rooms:
                if room.match_id!=match_id:
                    continue
                trace=(room.first_join_trace_id,room.second_join_trace_id)
                if reservation is None:
                    reservation=(revision,room.room_id,room.incarnation,trace)
                else:
                    assert reservation[1:]==(room.room_id,room.incarnation,trace)
            for delivery in message.settlements:
                if delivery.match_id!=match_id:
                    continue
                assert reservation is not None
                assert (delivery.first_join_trace_id,delivery.second_join_trace_id)==reservation[3]
                observed=(delivery.attempts,delivery.phase,delivery.trace_id)
                if not states or states[-1][1:]!=observed:
                    states.append((revision,*observed))
        assert cursor==len(payload)
    assert offset==len(blob) and not checkpoint
    assert [(attempts,phase) for _,attempts,phase,_ in states]==[(0,0),(1,1),(1,4)]
    assert not states[0][3] and states[1][3]==states[2][3]
    assert re.fullmatch(r"trace-[a-f0-9]{16}-[a-f0-9]{16}-[a-f0-9]{16}",states[1][3])
    assert reservation is not None
    assert reservation[1]==(1<<63)|match_id and reservation[2]>0
    assert len(set(reservation[3]))==2 and all(reservation[3])
    assert states[1][3]==reservation[3][0]
    assert len(route_versions)>=2 and route_versions[0][1]<route_versions[-1][1]
    assert reservation[0]<route_versions[0][0]<states[0][0]
    return states,reservation,route_versions

out=Path(__file__).parent/("room-settlement-trace-normal-"+str(time.time_ns())+".json")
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
        def match_join(self, key):
            state=super().match_join(key)
            if not hasattr(self,"join_ids"):
                self.join_ids={}
            self.join_ids.setdefault(key,self.request_id)
            return state
        def rpc(self, msg, payload, response_msg=None, error=None):
            reply=super().rpc(msg,payload,response_msg,error)
            assert self.request_id not in public_requests
            public_requests[self.request_id]=(msg,error or 0,"websocket" if self.ws else "tcp")
            return reply

    class Stack(PlannedRestartAcceptance):
        def connect(self, websocket=False):
            port=self.ports["gateway-ws" if websocket else "gateway"]
            peer=ObservedBot((port,websocket))
            peer.request_id=(len(self.peers)+1)*100000
            self.peers.append(peer)
            return peer

        def unchanged_journey(self):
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
            initial=self.alice.join_ids[101]
            assert scalar(self.alice.match_join(101),2)==self.alice_ticket
            self.original_match_joins=(initial,self.bob.join_ids[201])
            self.replay_match_join=self.alice.request_id
            assert scalar(self.bob.match_status(self.bob_ticket),13)==self.room
            assert self.bob.status()["match"]==self.match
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
        match_id=stack.report["settlement"]["match"]
        lifecycle,reservation,route_versions=settlements_from_wal(stack.cluster.root/"supervised-state/lobby/authority.wal",match_id)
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
settlement_trace=lifecycle[-1][3]
assert settlement_trace==reservation[3][0]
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
parents=[public_rows[key]["trace_id"] for key in stack.original_match_joins]
assert set(parents)==set(reservation[3])
assert public_rows[stack.replay_match_join]["trace_id"] not in reservation[3]
room_create_rows=[r for r in rows if r["trace_id"]==reservation[3][0]
                  and r["event"]=="rpc_result" and r["service"]=="room"]
assert len(room_create_rows)==1 and room_create_rows[0]["error_code"]==0
created_at=room_create_rows[0]["timestamp_unix_ms"]
shared_rpc=[row for row in rows if row["trace_id"]==settlement_trace and row["event"]=="rpc_result"]
storage_before=[row for row in shared_rpc if row["service"]=="storage" and row["timestamp_unix_ms"]<=created_at]
storage_after=[row for row in shared_rpc if row["service"]=="storage" and row["timestamp_unix_ms"]>created_at]
assert storage_before and len(storage_after)==1
settle_id=storage_after[0]["rpc_request_id"]
settlement_rpc=[row for row in shared_rpc if row["timestamp_unix_ms"]>created_at
                and row["rpc_request_id"]==settle_id and row["service"] in ("lobby","storage")]
assert Counter(row["service"] for row in settlement_rpc)=={"lobby":1,"storage":1}
assert settle_id and all(row["error_code"]==0 for row in settlement_rpc)
assert any(r["trace_id"]==reservation[3][0] and r["event"]=="rpc_result"
           and r["service"]=="lobby" and r["rpc_request_id"]==room_create_rows[0]["rpc_request_id"]
           and r["error_code"]==0 for r in rows)
assert len({row["trace_id"] for row in public_rows.values()})==len(public_requests)
supported={10,12,20,30,32,40,42,44,50,52,54,56,58}
assert set(coverage)=={"tcp","websocket"} and all(set(v)==supported for v in coverage.values())
counters=Counter()
closes=Counter()
mux_admitted=0
for f in stack.run_log_paths():
    if not f.name.endswith(".log"):
        continue
    text=f.read_text()
    for svc,w,q,d,crit,sink in re.findall(
        r"structured_log_close service=(\w+) written=(\d+) pending=(\d+) dropped=(\d+) critical_pending=(\d+) sink_failures=(\d+)",text):
        assert (int(q),int(d),int(crit),int(sink))==(0,0,0,0)
        counters[svc]+=int(w)
        closes[svc]+=1
    for line in text.splitlines():
        if line.startswith('{"service":"lobby","event":"lobby_room_input_mux"'):
            mux_admitted+=json.loads(line)["accepted"]
assert counters==by_service and sum(closes.values())==11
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
        "settlement_log_join":{"trace_id":settlement_trace,"result_services":["lobby","storage"],
            "rpc_request_id":settlement_rpc[0]["rpc_request_id"],
            "wal_revisions":[dict(revision=rev,attempts=attempts,phase=phase,has_trace=bool(trace)) for rev,attempts,phase,trace in lifecycle]},
        "room_create_lineage":{"reservation_revision":reservation[0],"incarnation":reservation[2],
           "join_traces":reservation[3],"original_requests":stack.original_match_joins,
           "idempotent_replay_request":stack.replay_match_join,"online_result_services":["gateway","lobby","room"],
           "room_create_rpc_request_id":room_create_rows[0]["rpc_request_id"],
           "persisted_room_owner_epochs":[dict(revision=rev,owner_epoch=epoch) for rev,epoch in route_versions],
           "settlement_uses_first_join_trace":True}}
out.write_text(json.dumps(result,indent=2)+"\n")
print(out)
print(json.dumps({k:v for k,v in result.items() if k not in ("artifacts","planned_restarts")}))

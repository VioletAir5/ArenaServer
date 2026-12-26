"""Bounded closed-WAL MatchStatus assignment/Create reconstruction; identities stay private."""
from pathlib import Path
import hashlib,json,struct,zlib,collections
D=Path(__file__).resolve().parent
R=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-ready-worker-dispatch")
ROOT=Path("/home/wzt/ArenaServer/.cache/d35-public-4ab4df4e")
helper=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-local-credit-backoff/.cache/normal-check/public-20261120-031355-7cff06c7/ReadyWalAttribution.py")
assert hashlib.sha256(helper.read_bytes()).hexdigest()=="ecbbf4ae14f5d822c5572bf3ae6893582196ba1d65ed1697ccbceed3f583f1c8"
ns={"__name__":"offline_functions","__file__":str(helper)}
exec(compile(helper.read_bytes(),str(helper),"exec"),ns)
wire,one,fields,identity,kv,wall=map(ns.get,["wire","one","fields","identity","kv","wall"])
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
a=D/"runtime-audit-formation.json"
assert sha(a)=="4f569e306ef875c0fb9d7138d333d1fc9f2474e5344b4a76b5e16f70a4e144e3"
audit=json.loads(a.read_text());assert audit["fixture_closed"] and audit["all_known_owned_births_gone"]
evidence=json.loads((D/"evidence.json").read_text());assert evidence["root"]==str(ROOT)
gateway=next((ROOT/"logs").glob("gateway-*.log"))
starts={};failed={};joins=collections.Counter();gateway_hash=hashlib.sha256()
with gateway.open("rb") as f:
    for raw in f:
        gateway_hash.update(raw);line=raw.decode(errors="replace");v=kv(line)
        if v.get("event")=="request_start" and v.get("msg_id")=="40":joins[int(v["connection_id"])]+=1
        if v.get("msg_id")!="44":continue
        key=(int(v["connection_id"]),int(v["request_id"]))
        if v.get("event")=="request_start":starts[key]=wall(line)
        if v.get("event")=="request_end" and v.get("code")=="1004":
            assert key not in failed;failed[key]={"end":wall(line),"start":starts.get(key)}
assert len(failed)==2 and len({x[0] for x in failed})==2
targets={key[0] for key in failed};bindings={};matched={};stored={}
U32=lambda b:struct.unpack(">I",b)[0];U64=lambda b:struct.unpack(">Q",b)[0]
zz=lambda n:(n>>1)^-(n&1)
def clock(raw):return zz(one(wire(raw),1))
W=ROOT/"state/lobby/authority.wal";before=W.stat();assert before.st_size<256*1024*1024
digest=hashlib.sha256();frames=0;last_binding_revision=None
with W.open("rb") as f:
    h=f.read(28);digest.update(h)
    assert h[:8]==b"ARLOBBY2" and U32(h[8:12])==2 and zlib.crc32(h[:24])==U32(h[24:28])
    revision=U64(h[12:20]);checkpoint=revision;cp=U32(h[20:24]);seen_checkpoint=set()
    while True:
        h=f.read(24)
        if not h:break
        digest.update(h);assert len(h)==24 and zlib.crc32(h[:20])==U32(h[20:24])
        length=U32(h[4:8]);current=U64(h[8:16]);assert 0<length<=16*1024*1024
        payload=f.read(length);digest.update(payload);assert len(payload)==length and zlib.crc32(payload)==U32(h[16:20])
        assert current==(revision if cp else revision+1)
        n=U32(payload[:4]);assert 0<n<=65536;p=4;seen=set();splices=0;updates=[]
        for _ in range(n):
            tag=payload[p];kn=U32(payload[p+1:p+5]);vn=U32(payload[p+5:p+9]);p+=9
            assert tag in (0,1,2) and 0<kn<=256 and p+kn+vn<=len(payload)
            key=payload[p:p+kn].decode();p+=kn;value=payload[p:p+vn];p+=vn
            assert key not in seen;seen.add(key)
            if cp:assert tag==1 and key not in seen_checkpoint;seen_checkpoint.add(key)
            if tag==2:
                assert key in stored and key in {"authority/core","authority/meta"} and len(value)>=12
                bn,pre,suf=struct.unpack(">III",value[:12]);assert bn==len(stored[key]) and pre+suf<=bn
                value=stored[key][:pre]+value[12:]+(stored[key][-suf:] if suf else b"");splices+=1
            if key in {"authority/core","authority/meta"}:
                if tag:stored[key]=value
                else:stored.pop(key,None)
            if tag and key.startswith("room-directory/room/"):updates.append(value)
        assert p==len(payload) and splices=={b"KVTX":0,b"KVSP":1,b"KVDS":2}[h[:4]]
        if not bindings and "authority/meta" in stored:
            found=collections.defaultdict(list)
            for num,raw in fields(stored["authority/meta"]):
                if num!=8:continue
                t=wire(raw);conn=one(t,2)
                if conn in targets:found[conn].append({"gateway":bytes(one(t,1,b"")),"handle":one(t,3),"player":one(t,4),"epoch":one(t,5)})
            if set(found)==targets:
                assert all(len(x)==1 for x in found.values())
                bindings={k:x[0] for k,x in found.items()};last_binding_revision=current
                for conn in targets:matched[conn]={"ticket":None,"assignment_revision":None,"reservation_revision":None,"create_revision":None}
        if bindings and "authority/core" in seen:
            core=wire(stored["authority/core"]);queue=wire(one(core,3,b""));registry=wire(one(core,2,b""))
            sessions={}
            for raw in registry.get(4,[]):
                row=wire(raw);snap=wire(one(row,1,b""))
                for conn,binding in bindings.items():
                    if one(snap,1)==binding["player"]:
                        assert one(snap,4)==binding["epoch"]
                        sessions[conn]=one(snap,2)
            for raw in queue.get(3,[]):
                row=wire(raw);player=one(row,2)
                for conn,binding in bindings.items():
                    if player!=binding["player"]:continue
                    m=matched[conn];ticket=one(row,1)
                    assert m["ticket"] in (None,ticket),"multiple target tickets"
                    assert conn in sessions and one(row,3)==sessions[conn]
                    m["ticket"]=ticket;m["session"]=sessions[conn]
                    if "first_ticket_revision" not in m:
                        m["first_ticket_revision"]=current;m["first_ticket_state"]=one(wire(one(row,6,b"")),1)
                        m["join_preparation_ns"]=clock(one(row,7,b""))
                    state=one(wire(one(row,6,b"")),1);match=one(row,10)
                    if state==2 and match:
                        if m["assignment_revision"] is None:
                            m["assignment_revision"]=current;m["match"]=match
                            m["assignment_preparation_ns"]=clock(one(row,8,b""))
                        assert m["match"]==match
                        if 14 in row:
                            room=one(wire(one(row,14,b"")),1)
                            m["room"]=room
                        if not one(row,13) and 9 in row and "create_preparation_ns" not in m:
                            m["release_revision"]=current;m["create_preparation_ns"]=clock(one(row,9,b""))
        if bindings and "authority/meta" in stored:
            for num,raw in fields(stored["authority/meta"]):
                if num!=11:continue
                row=wire(raw);match=one(row,3)
                for m in matched.values():
                    if m.get("match")!=match:continue
                    if m["reservation_revision"] is None:
                        m["reservation_revision"]=current;m["room"]=one(row,1);m["incarnation"]=one(row,2)
                        m["reservation_preparation_ns"]=zz(one(row,5))-10_000_000_000
                    assert m["room"]==one(row,1) and m["incarnation"]==one(row,2)
        for raw in updates:
            row=wire(raw);room=one(row,2);inc=one(row,3)
            for m in matched.values():
                if m.get("room")!=room or m.get("incarnation")!=inc:continue
                if m["create_revision"] is None:
                    image=wire(one(row,6,b""));runtime=wire(one(image,4,b""));managed=wire(one(runtime,4,b""));allocation=wire(one(managed,1,b""))
                    assert one(allocation,1)==m["match"]
                    members=[ns["member"](x) for x in allocation.get(2,[])]
                    assert any(x[0] in [v["player"] for v in bindings.values()] and x[1]==m["session"] for x in members)
                    m["create_revision"]=current;m["initial_image_tick"]=one(image,1);m["initial_image_logical"]=one(image,5)
        frames+=1
        if cp:cp-=1
        revision=current
assert not cp and identity(before)==identity(W.stat())
assert set(bindings)==targets
lobby=next((ROOT/"logs").glob("lobby-*.log"));lobby_hash=hashlib.sha256()
forming=collections.defaultdict(list);installs=collections.Counter()
with lobby.open("rb") as f:
    for raw in f:
        lobby_hash.update(raw);line=raw.decode(errors="replace");v=kv(line)
        for conn,m in matched.items():
            if v.get("event")=="room_phase" and v.get("phase")=="Forming" and int(v.get("room_id",0))==m.get("room") and int(v.get("match_id",0))==m.get("match"):
                forming[conn].append(wall(line))
            if v.get("event")=="session_install" and int(v.get("connection_id",0))==bindings[conn]["handle"]:
                assert int(v["player_id"])==bindings[conn]["player"] and int(v["session_id"])==m["session"] and int(v["epoch"])==bindings[conn]["epoch"]
                installs[conn]+=1
rows=[]
for index,(key,failure) in enumerate(sorted(failed.items())):
    conn=key[0];m=matched[conn];logs=forming[conn]
    assert m["assignment_revision"] and m["reservation_revision"] and m["create_revision"] and m.get("create_preparation_ns") is not None
    assert m["release_revision"]==m["create_revision"] and m["assignment_preparation_ns"]==m["reservation_preparation_ns"]
    assert joins[conn]==1 and installs[conn]==1
    rows.append({"failed_request_index":index,
      "mapping":{"one_public_Join":True,"unique_canonical_transport":True,"one_canonical_ticket":True,"ticket_matches_current_session":True,"matching_session_install":True,"reservation_match_and_room_equal_Create_managed_allocation":True},
      "canonical":{"first_ticket_revision":m["first_ticket_revision"],"first_ticket_state":m["first_ticket_state"],"assignment_revision":m["assignment_revision"],"reservation_revision":m["reservation_revision"],"Create_revision":m["create_revision"],"queue_release_same_revision":True,"assignment_or_reservation_before_retained_checkpoint":m["assignment_revision"]==checkpoint or m["reservation_revision"]==checkpoint,"assignment_preparation_ns":m["assignment_preparation_ns"],"Create_preparation_ns":m["create_preparation_ns"],"assignment_to_Create_preparation_ms":(m["create_preparation_ns"]-m["assignment_preparation_ns"])/1e6,"initial_image_tick":m["initial_image_tick"],"initial_image_logical":m["initial_image_logical"]},
      "log_wall_order":{"request_start":failure["start"].isoformat(sep=" ") if failure["start"] else None,"timeout":failure["end"].isoformat(sep=" "),"unique_Forming_publication":len(logs)==1,"post_Create_Forming_log":logs[0].isoformat(sep=" ") if len(logs)==1 else None,"Create_log_minus_request_start_ms":(logs[0]-failure["start"]).total_seconds()*1000 if len(logs)==1 and failure["start"] else None,"Create_log_minus_timeout_ms":(logs[0]-failure["end"]).total_seconds()*1000 if len(logs)==1 else None}})
result={"scope":"sanitized closed-WAL MatchStatus assignment/reservation-to-Create attribution, not per-request ACK timing or acceptance","source_commit":evidence["source_commit"],"run":str(D),"audit_sha256":sha(a),"decoder_sha256":sha(Path(__file__)),"helper_sha256":sha(helper),"wal":{"bytes":before.st_size,"sha256":digest.hexdigest(),"identity":identity(before),"checkpoint_revision":checkpoint,"last_revision":revision,"frames":frames,"all_CRC_revision_checkpoint_splice_checks":True,"identity_unchanged":True},"gateway_log_sha256":gateway_hash.hexdigest(),"lobby_log_sha256":lobby_hash.hexdigest(),"both_targets_same_canonical_assignment_and_room":len({(m["match"],m["room"],m["incarnation"]) for m in matched.values()})==1,"requests":rows,"source_pins":{p:sha(R/p) for p in ["services/lobby/src/LobbyService.cpp","services/lobby/src/RoomCoordinator.cpp","services/lobby/src/LobbyAuthority.cpp","services/match/src/MatchQueue.cpp","services/lobby/proto/lobby_state.proto","services/lobby/proto/authority_meta.proto"]},"limits":["Gateway request ID is not a canonical queue-operation key. One public Join and one session/ticket bind each target, not its particular Status Authority transaction.","Reservation deadline minus10s and ticket finished/reclaimFrom are original frozen preparation times, not final durable ACK timestamps.","Forming log is emitted after RoomCreate durable publication; cross-process wall logs cannot replace monotonic original deadline/ACK measurements.","Worker Create execution, Coordinator Action wait, Authority queue/build and post-room-wait second Status mutation cannot be separated from this WAL alone.","Compaction may hide history before checkpoint; observed target assignment/reservation/Create revision flags explicitly bound this."],"privacy":"No player/session/ticket/match/room/gateway/connection identities, raw payloads, credentials or checksum values emitted.","formalDay35":False}
out=D/"sanitized-match-assignment-create.json";assert not out.exists()
out.write_text(json.dumps(result,indent=2)+"\n")
print(json.dumps({"output":str(out),"sha256":sha(out),"same_room":result["both_targets_same_canonical_assignment_and_room"],"requests":rows},indent=2))

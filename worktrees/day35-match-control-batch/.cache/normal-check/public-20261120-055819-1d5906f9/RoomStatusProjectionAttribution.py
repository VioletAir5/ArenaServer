"""Anonymous RoomStatus first-projection attribution from closed WAL only."""
from pathlib import Path
import json,hashlib,struct,zlib,collections
D=Path(__file__).resolve().parent
R=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-match-control-batch")
ROOT=Path("/home/wzt/ArenaServer/.cache/d35-public-1d5906f9")
helper=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-local-credit-backoff/.cache/normal-check/public-20261120-031355-7cff06c7/ReadyWalAttribution.py")
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(helper)=="ecbbf4ae14f5d822c5572bf3ae6893582196ba1d65ed1697ccbceed3f583f1c8"
ns={"__name__":"offline_functions","__file__":str(helper)};exec(compile(helper.read_bytes(),str(helper),"exec"),ns)
wire,one,fields,identity,kv,wall=map(ns.get,["wire","one","fields","identity","kv","wall"])
audit=D/"runtime-audit-formation.json";assert sha(audit)=="eda70570d11e6b5bd4b638c65f2f3b090a0b859e6d690b2c93ac6e02524754d3"
a=json.loads(audit.read_text());assert a["fixture_closed"] and a["all_known_owned_births_gone"]
e=json.loads((D/"evidence.json").read_text());assert e["root"]==str(ROOT)
gateway=next((ROOT/"logs").glob("gateway-*.log"));starts={};failures={};readies=collections.defaultdict(list);gateway_hash=hashlib.sha256()
with gateway.open("rb") as f:
    for raw in f:
        gateway_hash.update(raw);line=raw.decode(errors="replace");v=kv(line)
        if v.get("event")=="request_start" and v.get("msg_id")=="54":readies[int(v["connection_id"])].append(wall(line))
        if v.get("msg_id")!="56":continue
        key=(int(v["connection_id"]),int(v["request_id"]))
        if v.get("event")=="request_start":starts[key]=wall(line)
        if v.get("event")=="request_end" and v.get("code")=="1004":
            assert key not in failures;failures[key]=wall(line)
assert len(failures)==2
targets={x[0] for x in failures};bindings={};mappings={};rooms={};stored={}
U32=lambda b:struct.unpack(">I",b)[0];U64=lambda b:struct.unpack(">Q",b)[0]
zz=lambda n:(n>>1)^-(n&1)
W=ROOT/"state/lobby/authority.wal";before=W.stat();assert before.st_size<256*1024*1024
digest=hashlib.sha256();frames=0
with W.open("rb") as f:
    h=f.read(28);digest.update(h);assert h[:8]==b"ARLOBBY2" and zlib.crc32(h[:24])==U32(h[24:28])
    revision=U64(h[12:20]);checkpoint=revision;cp=U32(h[20:24]);checkpoint_keys=set()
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
            if cp:assert tag==1 and key not in checkpoint_keys;checkpoint_keys.add(key)
            if tag==2:
                assert key in {"authority/core","authority/meta"} and key in stored and len(value)>=12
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
                row=wire(raw);conn=one(row,2)
                if conn in targets:found[conn].append({"handle":one(row,3),"player":one(row,4),"epoch":one(row,5)})
            if set(found)==targets:
                assert all(len(x)==1 for x in found.values());bindings={k:v[0] for k,v in found.items()}
        if bindings and len(mappings)<len(targets) and "authority/core" in seen:
            core=wire(stored["authority/core"]);registry=wire(one(core,2,b""))
            for raw in registry.get(4,[]):
                snapraw=next((v for n,v in fields(raw) if n==1),b"")
                player=next((v for n,v in fields(snapraw) if n==1),0)
                for conn,binding in bindings.items():
                    if player!=binding["player"] or conn in mappings:continue
                    snap=wire(snapraw)
                    if 6 not in snap:continue
                    assert one(snap,4)==binding["epoch"] and one(snap,3)==binding["handle"]
                    room=one(wire(one(snap,6,b"")),1)
                    mappings[conn]={"room":room,"session":one(snap,2),"epoch":one(snap,8),"binding_revision":current}
                    rooms.setdefault(room,{"rows":[]})
        for raw in updates:
            row=wire(raw);room=one(row,2)
            if room not in rooms:continue
            item=rooms[room];image=wire(one(row,6,b""));runtime=wire(one(image,4,b""));actor=wire(one(runtime,3,b""));managed=wire(one(runtime,4,b""))
            allocation=wire(one(managed,1,b""));members=[ns["member"](x) for x in allocation.get(2,[])]
            for conn,m in mappings.items():
                if m["room"]==room:assert (bindings[conn]["player"],m["session"],m["epoch"]) in members
            item["incarnation"]=one(row,3);item["match"]=one(allocation,1)
            actor_members=[ns["member"](one(wire(x),1,b"")) for x in actor.get(5,[])]
            online=[]
            for x in managed.get(8,[]):online += [bool(x)] if isinstance(x,int) else [bool(v) for v in x]
            registry=wire(one(wire(stored["authority/core"]),2,b""));roster=[];presence=[]
            for x in registry.get(4,[]):
                entry=wire(x);snap=wire(one(entry,1,b""))
                if 6 in snap and one(wire(one(snap,6,b"")),1)==room:
                    roster.append((one(snap,1),one(snap,2),one(snap,8)));presence.append(one(snap,5)==0 and bool(one(entry,4)))
            r={"revision":current,"physical_tick":one(image,1),"logical_tick":one(image,5),"cursor":one(image,3),"actor_players":len(actor_members),"registry_roster":len(roster),"exact_actor_members_equal_registry_roster":actor_members==roster,"managed_online_true":sum(online),"registry_online_valid":sum(presence),"phase":one(managed,6),"checksum_private":one(image,2)}
            if not item["rows"]:item["Create"]=dict(r)
            if "firstTick" not in item:
                for x in row.get(10,[]):
                    inp=wire(x);op=wire(one(inp,2,b""))
                    if one(op,2)==2:
                        c=wire(one(op,4,b""));auth=[wire(x) for x in c.get(2,[])]
                        item["firstTick"]={"revision":current,"logical":one(op,3),"sequence":one(inp,1),"frozen_preparation_ns":zz(one(c,4)),"roster_count":len(auth),"online_count":sum(bool(one(x,4)) for x in auth)}
                        break
            if "firstProjection" not in item and r["logical_tick"]>0 and actor_members==roster and len(roster)==2 and sum(online)==2:
                item["firstProjection"]=dict(r)
            if not item["rows"] or any(r[k]!=item["rows"][-1][k] for k in r if k!="revision"):item["rows"].append(r)
        frames+=1
        if cp:cp-=1
        revision=current
assert not cp and identity(before)==identity(W.stat()) and set(mappings)==targets
lobby=next((ROOT/"logs").glob("lobby-*.log"));lobby_hash=hashlib.sha256();forming=collections.defaultdict(list);ticklogs=collections.defaultdict(list)
with lobby.open("rb") as f:
    for raw in f:
        lobby_hash.update(raw);line=raw.decode(errors="replace");v=kv(line);room=int(v.get("room_id",0))
        if room not in rooms:continue
        item=rooms[room]
        if v.get("event")=="room_phase" and v.get("phase")=="Forming" and int(v.get("match_id",0))==item["match"]:forming[room].append(wall(line))
        projection=item.get("firstProjection")
        if projection and v.get("event")=="room_tick" and int(v.get("incarnation",0))==item["incarnation"] and int(v.get("tick",0))==projection["physical_tick"] and int(v.get("checksum",0))==projection["checksum_private"]:ticklogs[room].append(wall(line))
rows=[]
for index,(key,end) in enumerate(sorted(failures.items())):
    conn=key[0];room=mappings[conn]["room"];item=rooms[room];created=item.get("Create");projection=item.get("firstProjection");fl=forming[room];tl=ticklogs[room]
    def public(row):return {k:v for k,v in row.items() if k!="checksum_private"} if row else None
    rows.append({"failed_request_index":index,"request_start":str(starts[key]),"timeout":str(end),"Ready_requests_on_same_connection":len(readies[conn]),"first_Ready":str(readies[conn][0]) if readies[conn] else None,"canonical_Create":public(created),"first_cutoff":item.get("firstTick"),"first_projection_candidate":public(projection),"Create_may_predate_checkpoint":bool(created and created["revision"]==checkpoint),"unique_Create_Forming_log":len(fl)==1,"Create_post_WAL_wall_log":str(fl[0]) if len(fl)==1 else None,"Create_log_minus_request_start_ms":(fl[0]-starts[key]).total_seconds()*1000 if len(fl)==1 else None,"Create_log_minus_timeout_ms":(fl[0]-end).total_seconds()*1000 if len(fl)==1 else None,"unique_projection_tick_log":len(tl)==1,"projection_post_WAL_wall_log":str(tl[0]) if len(tl)==1 else None,"projection_log_minus_timeout_ms":(tl[0]-end).total_seconds()*1000 if len(tl)==1 else None})
for item in rooms.values():
    for row in item["rows"]:row.pop("checksum_private",None)
result={"scope":"anonymous closed-WAL RoomStatus pre-Ready/Create/first-projection attribution","source_commit":e["source_commit"],"run":str(D),"audit_sha256":sha(audit),"decoder_sha256":sha(Path(__file__)),"helper_sha256":sha(helper),"wal":{"bytes":before.st_size,"sha256":digest.hexdigest(),"identity":identity(before),"checkpoint_revision":checkpoint,"last_revision":revision,"frames":frames,"all_CRC_revision_checkpoint_splice_valid":True,"unchanged":True},"gateway_log_sha256":gateway_hash.hexdigest(),"lobby_log_sha256":lobby_hash.hexdigest(),"targets_share_room":len(rooms)==1,"requests":rows,"source_pins":{p:sha(R/p) for p in ["services/lobby/src/LobbyService.cpp","services/lobby/src/LobbyAuthority.cpp","shared/proto/room.proto","services/lobby/proto/lobby_state.proto"]},"limits":["No public request ID is stored as a canonical RoomStatus operation. Attribution uses unique transport and exact registry/allocation player/session/member tuple internally.","Create actor0/roster2 definitively fails queryImageCurrent's membership-size gate. First projection candidate matches committed registry member tuples and online bitmap, but a read's actual now/token/lease freshness is not recorded.","Post-WAL formatted wall logs give relative wall order, not exact monotonic publication/ACK/deadline or actual Worker/Co/AH stage durations.","Original due/ordinal and precise first-cutoff durable ACK timestamp are not persisted; a retained unchanged image log must not be assigned to a later cutoff admission.","No source mutations or native/business processes executed."],"privacy":"No player/session/ticket/match/room/incarnation/gateway/connection identities, raw payloads or checksum values emitted.","formalDay35":False}
out=D/"sanitized-roomstatus-first-projection.json";assert not out.exists()
out.write_text(json.dumps(result,indent=2)+"\n")
print(json.dumps({"output":str(out),"sha256":sha(out),"same_room":result["targets_share_room"],"requests":rows},indent=2))

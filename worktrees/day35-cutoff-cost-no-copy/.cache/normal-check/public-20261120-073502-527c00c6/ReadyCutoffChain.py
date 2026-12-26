"""Read-only, bounded offline Ready attribution; emits no raw business identities."""
from pathlib import Path
import argparse, collections, datetime, hashlib, json, re, struct, zlib

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def fields(raw):
    data=memoryview(raw);p=0
    def varint():
        nonlocal p
        out=0
        for shift in range(0,70,7):
            assert p<len(data),"short varint"
            byte=data[p];p+=1;out|=(byte&127)<<shift
            if byte<128:return out
        raise AssertionError("oversized varint")
    while p<len(data):
        tag=varint();number,kind=tag>>3,tag&7;assert number
        if kind==0:value=varint()
        elif kind in (1,5):
            size=8 if kind==1 else 4;assert p+size<=len(data)
            value=data[p:p+size];p+=size
        elif kind==2:
            size=varint();assert p+size<=len(data)
            value=data[p:p+size];p+=size
        else:raise AssertionError("unsupported wire type")
        yield number,value

def wire(raw):
    out=collections.defaultdict(list)
    for key,value in fields(raw):out[key].append(value)
    return out
def one(data,key,default=0):return data.get(key,[default])[0]
def member(raw):
    row=wire(raw);return tuple(one(row,k) for k in [1,2,3])
def wall(line):
    found=re.match(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\]",line)
    return datetime.datetime.fromisoformat(found.group(1)) if found else None
def kv(line):return dict(re.findall(r"([A-Za-z_]+)=([^\s]+)",line))
def identity(st):return [st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns]

def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("--run",required=True,type=Path)
    cli.add_argument("--root",required=True,type=Path)
    cli.add_argument("--source",required=True,type=Path)
    args=cli.parse_args();run=args.run;root=args.root;source=args.source
    audit=run/"runtime-audit-formation.json";a=json.loads(audit.read_text())
    assert a["fixture_closed"] and a["all_known_owned_births_gone"]
    assert sha(audit)=="a6a81cb77d0f75b7534377185da44ce629deb6b98b6a0ce215836ea6a786fc49"
    evidence=json.loads((run/"evidence.json").read_text());assert evidence["root"]==str(root)
    gateway=next((root/"logs").glob("gateway-*.log"));lobby=next((root/"logs").glob("lobby-*.log"))
    assert gateway.stat().st_size<64*1024*1024 and lobby.stat().st_size<64*1024*1024
    failed={};starts=collections.Counter();start_when={};gateway_hash=hashlib.sha256()
    with gateway.open("rb") as log:
        for raw in log:
            gateway_hash.update(raw);line=raw.decode(errors="replace");v=kv(line)
            if v.get("msg_id")!="54":continue
            if v.get("event")=="request_start":
                start_key=(int(v["connection_id"]),int(v["request_id"]))
                assert start_key not in start_when
                start_when[start_key]=wall(line)
                starts[start_key[0]]+=1
            if v.get("event")=="request_end" and v.get("code")=="1004":
                key=(int(v["connection_id"]),int(v["request_id"]))
                assert key not in failed
                failed[key]={"connection":key[0],"wire_request_id":key[1],"gateway_end":wall(line)}
    assert len(failed)==4,"unexpected Ready timeout count"
    targets={conn for conn,_ in failed};assert len(targets)<=16
    wal=root/"state/lobby/authority.wal";before=wal.stat();assert before.st_size<256*1024*1024
    digest=hashlib.sha256();stored={};bindings={};handle_map={};operations={};transition_count=0
    history={}; zz=lambda n:(n>>1)^-(n&1)
    U32=lambda b:struct.unpack(">I",b)[0];U64=lambda b:struct.unpack(">Q",b)[0]
    frame_count=0;max_frame=0;check_keys=set()
    with wal.open("rb") as stream:
        header=stream.read(16);digest.update(header)
        if header[:8]==b"ARLOBBY2":
            extra=stream.read(12);digest.update(extra);header+=extra
            assert U32(header[8:12])==2 and zlib.crc32(header[:24])==U32(header[24:28])
            revision=U64(header[12:20]);cp=U32(header[20:24]);checkpoint_revision=revision
        else:
            assert header[:8]==b"ARLOBBY1" and U32(header[8:12])==1
            assert zlib.crc32(header[:12])==U32(header[12:16])
            revision=0;cp=0;checkpoint_revision=0
        while True:
            h=stream.read(24)
            if not h:break
            digest.update(h);assert len(h)==24 and h[:4] in [b"KVTX",b"KVSP",b"KVDS"]
            assert zlib.crc32(h[:20])==U32(h[20:24])
            size=U32(h[4:8]);current=U64(h[8:16]);max_frame=max(max_frame,size)
            assert 0<size<=16*1024*1024
            payload=stream.read(size);digest.update(payload)
            assert len(payload)==size and zlib.crc32(payload)==U32(h[16:20])
            assert current==(revision if cp else revision+1)
            count=U32(payload[:4]);assert 0<count<=65536;p=4;seen=set();splices=0;updates=[]
            for _ in range(count):
                assert p+9<=len(payload)
                tag=payload[p];kn=U32(payload[p+1:p+5]);vn=U32(payload[p+5:p+9]);p+=9
                assert 0<kn<=256 and p+kn+vn<=len(payload) and tag in [0,1,2]
                key=payload[p:p+kn].decode();p+=kn;value=payload[p:p+vn];p+=vn
                assert key not in seen;seen.add(key)
                if cp:assert tag==1 and key not in check_keys;check_keys.add(key)
                if tag==2:
                    assert key in {"authority/core","authority/meta"} and key in stored and len(value)>=12
                    bn,pre,suf=struct.unpack(">III",value[:12])
                    assert len(stored[key])==bn and pre+suf<=bn
                    value=stored[key][:pre]+value[12:]+(stored[key][-suf:] if suf else b"")
                    assert len(value)>vn;splices+=1
                if key in {"authority/core","authority/meta"}:
                    if tag:stored[key]=value
                    else:stored.pop(key,None)
                if tag and key.startswith("room-directory/room/"):updates.append(value)
            assert p==len(payload) and splices=={b"KVTX":0,b"KVSP":1,b"KVDS":2}[h[:4]]
            if not bindings and "authority/meta" in stored:
                found=collections.defaultdict(list)
                for field,row in fields(stored["authority/meta"]):
                    if field!=8:continue
                    v=wire(row);external=one(v,2)
                    if external in targets:
                        found[external].append({"handle":one(v,3),"player":one(v,4),
                            "epoch":one(v,5),"gateway":bytes(one(v,1,b""))})
                if set(found)==targets:
                    assert all(len(v)==1 for v in found.values())
                    bindings={k:v[0] for k,v in found.items()}
                    handle_map={v["handle"]:k for k,v in bindings.items()}
                    assert len(handle_map)==len(bindings)
                    binding_revision=current
            target_players={x["player"] for x in bindings.values()}
            for value in updates:
                room=wire(value);room_id=one(room,2);inc=one(room,3)
                image=wire(one(room,6,b""));runtime=wire(one(image,4,b""))
                managed=wire(one(runtime,4,b""));allocation=wire(one(managed,1,b""))
                members=[member(x) for x in allocation.get(2,[])]
                track=any(x[0] in target_players for x in members)
                if track:
                    item=history.setdefault((room_id,inc),{"heads":{},"cutoffs":{},"tail_roster":len(members)})
                    logical=one(image,5)
                    item["heads"].setdefault(logical,{"revision":current,"logical":logical,"physical":one(image,1),
                         "cursor":one(image,3),"private_checksum":one(image,2),"phase":one(managed,6),"is_checkpoint":bool(cp)})
                for raw_input in room.get(10,[]):
                    inp=wire(raw_input);op_raw=one(inp,2,b"");op=wire(op_raw)
                    if track and one(op,2)==2:
                        logical=one(op,3); sequence=one(inp,1)
                        preparation=zz(one(wire(one(op,4,b"")),4))
                        value={"revision":current,"sequence":sequence,"logical":logical,
                               "frozen_preparation_ns":preparation,"is_checkpoint":bool(cp)}
                        before_cutoff=item["cutoffs"].setdefault(logical,value)
                        assert before_cutoff["sequence"]==sequence and before_cutoff["frozen_preparation_ns"]==preparation
                    if one(op,2)!=1:continue
                    cmd=wire(one(op,4,b""));auth=wire(one(cmd,3,b""));handle=one(auth,3)
                    if handle not in handle_map:continue
                    conn=handle_map[handle];binding=bindings[conn];who=member(one(auth,1,b""))
                    assert one(cmd,2)==2 and one(cmd,4)==inc and one(cmd,9)==1
                    assert who[0]==binding["player"] and one(auth,2)==binding["epoch"] and who in members
                    seq=one(inp,1);key=bytes(one(op,1,b"")).decode();assert key==str(seq)
                    unique=(conn,room_id,inc,seq)
                    if unique not in operations:
                        operations[unique]={"connection":conn,"room":room_id,"incarnation":inc,"sequence":seq,
                            "operation_key":key,"fingerprint":hashlib.sha256(op_raw).digest(),
                            "member":who,"epoch":one(auth,2),"accepted_revision":current,
                            "applied_revision":None,"last_receipt_applied":None,"first_applied_image":None}
                for entry in [x for x in operations.values() if x["room"]==room_id and x["incarnation"]==inc]:
                    matching=[]
                    for raw_receipt in room.get(11,[]):
                        rc=wire(raw_receipt)
                        if bytes(one(rc,1,b"")).decode()==entry["operation_key"]:matching.append(rc)
                    if not matching:
                        entry["last_receipt_applied"]=None
                        continue
                    assert len(matching)==1;rc=matching[0]
                    assert one(rc,2)==entry["sequence"] and bytes(one(rc,3,b""))==entry["fingerprint"]
                    applied=bool(one(rc,5));entry["last_receipt_applied"]=applied
                    if applied and entry["applied_revision"] is None:
                        entry["applied_revision"]=current
                        response=wire(one(rc,6,b""));ready_bits=[]
                        for x in managed.get(7,[]):
                            ready_bits += [bool(x)] if isinstance(x,int) else [bool(y) for y in x]
                        slot=members.index(entry["member"])
                        entry["business_success"]=(one(response,4)==55 and 55 in response)
                        entry["managed_ready_true"]=(slot<len(ready_bits) and ready_bits[slot])
                        entry["response_error_code"]=(one(wire(one(response,14,b"")),1) if 14 in response else None)
                        entry["first_applied_image"]={"tick":one(image,1),"logical":one(image,5),
                            "checksum":one(image,2),"phase":one(managed,6),"cursor":one(image,3)}
                        entry["applied_frame_has_both_core_meta"]={"authority/core","authority/meta"}<=seen
                        transition_count+=1
            if cp:cp-=1
            revision=current;frame_count+=1
        assert not cp
    after=wal.stat();assert identity(before)==identity(after)
    assert len(bindings)==len(targets)
    byconn=collections.defaultdict(list)
    for entry in operations.values():byconn[entry["connection"]].append(entry)
    for conn in targets:assert len(byconn[conn])==1,("ambiguous/missing retained Ready",len(byconn[conn]))
    matches=collections.defaultdict(list);installs=collections.Counter();lobby_hash=hashlib.sha256()
    images=collections.defaultdict(list)
    for entry in operations.values():
        if entry["applied_revision"] is not None:
            image=entry["first_applied_image"]
            images[(entry["room"],entry["incarnation"],image["tick"],image["checksum"])].append(entry["connection"])
    tick_heads={}
    forming_heads={}
    rooms_for_ready={(entry["room"],entry["incarnation"]) for entry in operations.values()}
    assert 1<=len(rooms_for_ready)<=4
    for room in rooms_for_ready:
        for logical, h in history[room]["heads"].items():
            if logical:
                k=(*room,h["physical"],h["private_checksum"])
                tick_heads.setdefault(k,[]).append(h)
        h0=history[room]["heads"].get(0)
        if h0 is not None:
            forming_heads[room[0]]=h0
    with lobby.open("rb") as log:
        for raw in log:
            lobby_hash.update(raw);line=raw.decode(errors="replace");v=kv(line)
            if v.get("event")=="session_install" and v.get("connection_id","").isdigit():
                handle=int(v["connection_id"])
                if handle in handle_map:
                    conn=handle_map[handle];binding=bindings[conn];entry=byconn[conn][0]
                    assert int(v["player_id"])==binding["player"] and int(v["epoch"])==binding["epoch"]
                    assert int(v["session_id"])==entry["member"][1]
                    installs[conn]+=1
            if v.get("event")=="room_phase" and v.get("phase")=="Forming":
                h=forming_heads.get(int(v.get("room_id",0)))
                if h is not None:
                    h.setdefault("wall",[]).append(wall(line))
            if v.get("event")=="room_tick":
                key=tuple(int(v[k]) for k in ["room_id","incarnation","tick","checksum"])
                for conn in images.get(key,[]):matches[conn].append(wall(line))
                for h in tick_heads.get(key,[]):h.setdefault("wall",[]).append(wall(line))
    rows=[]
    room_groups={}
    def public_head(h, start, end):
        if h is None:return None
        stamps=h.get("wall",[])
        row={k:v for k,v in h.items() if k not in ("wall","private_checksum")}
        row["unique_post_WAL_wall_log"]=len(stamps)==1
        if len(stamps)==1:
            row["after_Ready_start_ms"]=round((stamps[0]-start).total_seconds()*1000,3)
            row["after_Ready_timeout_ms"]=round((stamps[0]-end).total_seconds()*1000,3)
        return row
    for request_index,((conn,request),failure) in enumerate(sorted(failed.items())):
        entry=byconn[conn][0];image=entry["first_applied_image"];logs=matches[conn]
        room=(entry["room"],entry["incarnation"])
        room_group=room_groups.setdefault(room,len(room_groups))
        h=history[room]
        cutoff=max((c for c in h["cutoffs"].values() if c["sequence"]<entry["sequence"]),key=lambda c:c["sequence"])
        cover=min((c for c in h["cutoffs"].values() if c["sequence"]>entry["sequence"]),key=lambda c:c["sequence"])
        last=h["heads"][cover["logical"]]
        pred=h["heads"][cutoff["logical"]]
        assert cutoff["logical"]+1==cover["logical"] and cutoff["sequence"]<entry["sequence"]<cover["sequence"]
        assert cutoff["revision"]<=entry["accepted_revision"]<=pred["revision"]<=cover["revision"]<=last["revision"]==entry["applied_revision"]
        start=start_when[(conn,request)]
        end=failure["gateway_end"]
        assert start and end
        timeline={"head_at_create":public_head(h["heads"].get(0),start,end),
                "predecessor_cutoff":cutoff,"predecessor_apply":public_head(pred,start,end),
                "covering_cutoff":cover,"covering_apply":public_head(last,start,end),
                "covering_cutoff_reuses_predecessor_Apply_transaction":cover["revision"]==pred["revision"],
                "cutoff_preparation_gap_ms":(cover["frozen_preparation_ns"]-cutoff["frozen_preparation_ns"])/1e6,
                "Ready_gateway_context_ms":(end-start).total_seconds()*1000,
                "scoping":"Frozen monotonic preparation and post-publication wall clocks must not be directly subtracted."}
        if pred.get("wall") and last.get("wall") and len(pred["wall"])==len(last["wall"])==1:
            timeline["predecessor_to_covering_Apply_wall_ms"]=(last["wall"][0]-pred["wall"][0]).total_seconds()*1000
        rows.append({"request_index":request_index,"room_group":room_group,"Ready_calls_on_connection":starts[conn],"timeline":timeline,
            "mapping":{"unique_canonical_transport":True,"matching_session_install_count":installs[conn],
                       "command_matches_transport_epoch_and_handle":True,"command_member_matches_managed_allocation":True,
                       "wire_request_id_persisted_in_operation_key":False,
                       "attribution_unique":starts[conn]==1 and installs[conn]==1},
            "canonical":{"sequence":entry["sequence"],
                         "accepted_revision":entry["accepted_revision"],"applied_revision":entry["applied_revision"],
                         "applied_by_final_drain":entry["applied_revision"] is not None,
                         "last_retained_receipt_applied":entry["last_receipt_applied"],
                         "business_ready_response":entry.get("business_success"),
                         "managed_ready_true_at_application":entry.get("managed_ready_true"),
                         "response_error_code":entry.get("response_error_code"),
                         "first_applied_image":{k:v for k,v in image.items() if k!="checksum"} if image else None},
            "log_wall_order":{"gateway_timeout":failure["gateway_end"].isoformat(sep=" "),
                              "unique_matching_post_WAL_tick_log":len(logs)==1,
                              "post_WAL_tick_log":logs[0].isoformat(sep=" ") if len(logs)==1 else None,
                              "post_WAL_log_minus_Gateway_timeout_ms":
                                  (logs[0]-failure["gateway_end"]).total_seconds()*1000 if len(logs)==1 else None,
                              "scope":"shared-host formatted wall-log order only; no monotonic exact ACK/deadline latency or cleanup-start bound"}})
    sources=["services/lobby/src/RoomIngress.cpp","services/lobby/src/RoomMigration.cpp","services/lobby/src/LobbyAuthority.cpp",
             "services/lobby/proto/authority_meta.proto","services/lobby/proto/lobby_state.proto","shared/proto/room.proto","shared/proto/envelope.proto"]
    result={"scope":"sanitized read-only closed WAL Ready attribution; no formal acceptance",
        "source_commit":evidence["source_commit"],"source_pins":{p:sha(source/p) for p in sources},
        "run":str(run),"run_evidence_sha256":sha(run/"evidence.json"),"audit_sha256":sha(audit),
        "decoder_sha256":sha(Path(__file__)),"gateway_log_sha256":gateway_hash.hexdigest(),"lobby_log_sha256":lobby_hash.hexdigest(),
        "wal":{"path":str(wal),"sha256":digest.hexdigest(),"identity":identity(before),"bytes":before.st_size,
               "frames":frame_count,"checkpoint_revision":checkpoint_revision,"last_revision":revision,
               "max_frame_payload_bytes":max_frame,"all_frame_header_payload_CRCs_valid":True,
               "all_revision_checkpoint_mutation_splice_checks_valid":True,"closed_identity_unchanged":True,
               "binding_revision":binding_revision,"retained_state":"only original Core/Meta splice bases; room data frame-local",
               "validation_scope":"source-grounded structural decoder, not production full metadata/replay recovery validation"},
        "requests":rows,"privacy":"No raw credentials, payloads, worker/gateway names, player/session/ticket/room/connection/request IDs or checksum values emitted.",
        "limits":["Ready wire request ID is not canonical key; attribution uses one observed Ready per external connection and exact unique canonical/session bindings.",
                  "Applied means retained successful RoomReadyResponse plus managed ready state, not merely an applied error receipt.",
                  "By-final-drain does not prove before original public deadline, before connection close, or before cleanup began.",
                  "Cross-process wall-log timestamp order cannot replace monotonic per-request/final-durable-ACK observations."],
        "formalDay35":False}
    out=run/"sanitized-ready-cutoff-chain.json";assert not out.exists()
    with out.open("x") as f:json.dump(result,f,indent=2);f.write("\n")
    print(json.dumps({"output":str(out),"sha256":sha(out),"frames":frame_count,"requests":[
        {"request_index":r["request_index"],"room_group":r["room_group"],"accepted_revision":r["canonical"]["accepted_revision"],
         "applied_revision":r["canonical"]["applied_revision"],"chain":r["timeline"],"business_ready_response":r["canonical"]["business_ready_response"],
         "post_WAL_log_minus_timeout_ms":r["log_wall_order"]["post_WAL_log_minus_Gateway_timeout_ms"]}
        for r in rows]},indent=2))
if __name__=="__main__":main()

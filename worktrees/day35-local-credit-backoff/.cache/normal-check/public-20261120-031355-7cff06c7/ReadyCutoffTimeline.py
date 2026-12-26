"""Source-grounded ordered cutoff timeline for the closed Ready attribution."""
from pathlib import Path
import hashlib,json,struct,zlib,datetime,re
D=Path(__file__).resolve().parent
prior_path=D/"sanitized-ready-wal-attribution-v2.json"
prior=json.loads(prior_path.read_text())
helper=D/"ReadyWalAttribution.py"
assert hashlib.sha256(helper.read_bytes()).hexdigest()=="ecbbf4ae14f5d822c5572bf3ae6893582196ba1d65ed1697ccbceed3f583f1c8"
ns={"__name__":"private_offline_helpers","__file__":str(helper)}
exec(compile(helper.read_bytes(),str(helper),"exec"),ns)
wire,one,identity=ns["wire"],ns["one"],ns["identity"]
U32=lambda x:struct.unpack(">I",x)[0]
U64=lambda x:struct.unpack(">Q",x)[0]
zz=lambda n:(n>>1)^-(n&1)
targets={(r["canonical"]["room_id"],r["canonical"]["incarnation"]) for r in prior["requests"]}
assert len(targets)==1
room_id,inc=next(iter(targets));key_target=f"room-directory/room/{room_id}/{inc}"
ready_sequences=sorted(r["canonical"]["sequence"] for r in prior["requests"])
W=Path(prior["wal"]["path"]);before=W.stat();digest=hashlib.sha256();stored={};rows=[];frames=[];tick_first={}
with W.open("rb") as f:
    header=f.read(28);digest.update(header)
    assert header[:8]==b"ARLOBBY2" and zlib.crc32(header[:24])==U32(header[24:28])
    revision=U64(header[12:20]);cp=U32(header[20:24]);checkpoint=revision
    while True:
        h=f.read(24)
        if not h:break
        digest.update(h);assert len(h)==24 and zlib.crc32(h[:20])==U32(h[20:24])
        length=U32(h[4:8]);current=U64(h[8:16]);assert 0<length<=16*1024*1024
        payload=f.read(length);digest.update(payload);assert len(payload)==length and zlib.crc32(payload)==U32(h[16:20])
        assert current==(revision if cp else revision+1)
        n=U32(payload[:4]);p=4;seen=set();splices=0;target=None;room_writes=replay_writes=0
        for _ in range(n):
            tag=payload[p];kn=U32(payload[p+1:p+5]);vn=U32(payload[p+5:p+9]);p+=9
            assert 0<kn<=256 and p+kn+vn<=len(payload)
            key=payload[p:p+kn].decode();p+=kn;value=payload[p:p+vn];p+=vn
            assert key not in seen;seen.add(key);assert tag in (0,1,2)
            if tag==2:
                assert key in stored and len(value)>=12
                bn,pre,suf=struct.unpack(">III",value[:12]);assert len(stored[key])==bn and pre+suf<=bn
                value=stored[key][:pre]+value[12:]+(stored[key][-suf:] if suf else b"");splices+=1
            if key in {"authority/core","authority/meta"}:
                if tag:stored[key]=value
                else:stored.pop(key,None)
            if key.startswith("room-directory/room/"):room_writes+=1
            if key.startswith("room-directory/replay/"):replay_writes+=1
            if key==key_target and tag:target=value
        assert p==len(payload) and splices=={b"KVTX":0,b"KVSP":1,b"KVDS":2}[h[:4]]
        frames.append({"revision":current,"room_writes":room_writes,"replay_writes":replay_writes,
                       "core": "authority/core" in seen,"meta":"authority/meta" in seen})
        if target is not None:
            r=wire(target);im=wire(one(r,6,b""));rt=wire(one(im,4,b""));managed=wire(one(rt,4,b""))
            receipts={}
            for raw in r.get(11,[]):
                v=wire(raw);name=bytes(one(v,1,b"")).decode()
                if name in {"tick/"+str(x) for x in range(1,9)} or name in {str(x) for x in ready_sequences}:
                    receipts[name]={"sequence":one(v,2),"expires_ns":zz(one(v,4)),"applied":bool(one(v,5))}
            inbox=[]
            for raw in r.get(10,[]):
                inp=wire(raw);op=wire(one(inp,2,b""));kind=one(op,2);seq=one(inp,1)
                entry={"sequence":seq,"kind":"Tick" if kind==2 else "Ready" if kind==1 else "Other",
                       "logical":one(op,3)}
                if kind==2:
                    c=wire(one(op,4,b""));now=zz(one(c,4))
                    entry.update(frozen_domain_ns=now,wall_ms=one(c,5),roster_count=len(c.get(2,[])))
                    name=bytes(one(op,1,b"")).decode()
                    if name in receipts:entry["receipt_retention_ns"]=receipts[name]["expires_ns"]-now
                    if entry["logical"] not in tick_first:
                        tick_first[entry["logical"]]={"accepted_revision":current,**entry}
                inbox.append(entry)
            row={"revision":current,"owner_epoch":one(r,5),"lifecycle":one(r,14),
                 "image_physical":one(im,1),"image_logical":one(im,5),"image_cursor":one(im,3),
                 "image_checksum_internal":one(im,2),"managed_phase":one(managed,6),
                 "admitted_tick":one(r,8),"next_sequence":one(r,7),
                 "inbox":inbox,"receipts":receipts}
            # Keep only target state transitions; no payload/member identifiers retained.
            if not rows or any(row[k]!=rows[-1][k] for k in row if k not in ["revision"]):
                rows.append(row)
        if cp:cp-=1
        revision=current
assert not cp and identity(before)==identity(W.stat()) and digest.hexdigest()==prior["wal"]["sha256"]
accept=next(r for r in rows if all(str(seq) in r["receipts"] for seq in ready_sequences))
applied=next(r for r in rows if all(r["receipts"].get(str(seq),{}).get("applied") for seq in ready_sequences))
containing=[(r,t) for r in rows for t in r["inbox"]
            if t["kind"]=="Tick" and t["sequence"]>max(ready_sequences)
            and all(any(x["sequence"]==seq for x in r["inbox"]) for seq in ready_sequences)]
assert containing
contain_row,contain_tick=containing[0]
old_ticks=[x for x in accept["inbox"] if x["kind"]=="Tick" and x["sequence"]<min(ready_sequences)]
assert len(old_ticks)==1
old=old_ticks[0];retention=contain_tick["receipt_retention_ns"]
assert retention==10_000_000_000 and all(x.get("receipt_retention_ns",retention)==retention for x in tick_first.values())
ready_frozen={str(seq):accept["receipts"][str(seq)]["expires_ns"]-retention for seq in ready_sequences}
assert len(set(ready_frozen.values()))==1
ready_now=next(iter(ready_frozen.values()))
old_apply=next(r for r in rows if r["image_cursor"]>=old["sequence"])
# Match exact post-WAL physical-image logs internally with checksum, emit no checksum.
lobby=next((W.parents[2]/"logs").glob("lobby-*.log"));log_matches={}
with lobby.open() as f:
    for line in f:
        v=ns["kv"](line)
        if v.get("event")!="room_tick" or int(v.get("room_id",0))!=room_id or int(v.get("incarnation",0))!=inc:continue
        for r in rows:
            if int(v["tick"])==r["image_physical"] and int(v["checksum"])==r["image_checksum_internal"]:
                log_matches[r["revision"]]=ns["wall"](line).isoformat(sep=" ")
image_origins={}
for r in rows:
    image_key=(r["image_physical"],r["image_checksum_internal"])
    origin=image_origins.setdefault(image_key,r["revision"])
    r.pop("image_checksum_internal")
    r["image_tick_publication_wall_log"]=log_matches.get(r["revision"])
    r["image_tick_publication_origin_revision"]=origin
between=[f for f in frames if accept["revision"]<f["revision"]<=contain_row["revision"]]
next_due_latest=old["frozen_domain_ns"]+50_000_000
result={"scope":"sanitized read-only closed ordered Ready/cutoff reconstruction; not exact scheduled due or final ACK latency",
"source_commit":prior["source_commit"],"run":str(D),"prior_attribution_sha256":hashlib.sha256(prior_path.read_bytes()).hexdigest(),
"decoder_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
"wal_sha256":digest.hexdigest(),"wal_unchanged":True,"all_CRC_revision_splice_frames_verified":len(frames),
"room_id":room_id,"incarnation":inc,"Ready_sequences":ready_sequences,
"ready_accept_revision":accept["revision"],"ready_frozen_preparation_ns":ready_frozen,
"predecessor_tick":old,"predecessor_apply_revision":old_apply["revision"],
"first_tick_containing_both_Ready":contain_tick,"first_containing_tick_revision":contain_row["revision"],
"ready_apply_revision":applied["revision"],
"frozen_clock_deltas_ms":{"Ready_accept_minus_predecessor_cutoff":(ready_now-old["frozen_domain_ns"])/1e6,
"containing_cutoff_minus_Ready_accept":(contain_tick["frozen_domain_ns"]-ready_now)/1e6,
"containing_cutoff_minus_predecessor_cutoff":(contain_tick["frozen_domain_ns"]-old["frozen_domain_ns"])/1e6},
"scheduled_due":{"exact":None,"reason":"original ScheduleCell.firstDue/ordinal/due and scheduleOrigin are not persisted in the Directory/WAL; no armed ACK report exists",
"conditional_auto_tick_upper_bound":"Under unchanged actual production autoTicks and same OwnerClock, predecessor due<=its frozen admission time; next original ordinal due<=that time+50ms",
"next_due_latest_bound_ns":next_due_latest,
"maximum_due_only_wait_from_Ready_accept_ms":max(0,next_due_latest-ready_now)/1e6,
"does_not_prove":"No exact firstDue, original ordinal, observed debt count, final ACK timestamp, actual Co dispatch or queue placement is inferred."},
"intervening_frames":{"count":len(between),"CoreMeta_only":sum(f["core"] and f["meta"] and not f["room_writes"] and not f["replay_writes"] for f in between),
"with_room_writes":sum(bool(f["room_writes"]) for f in between)},
"selected_frame_shapes":[f for f in frames if f["revision"] in {accept["revision"],old_apply["revision"],contain_row["revision"],applied["revision"]}],
"Ready_canonical_preparation_skew_ns":max(ready_frozen.values())-min(ready_frozen.values()),
"next_piggyback_cutoff_after_Ready_apply":tick_first.get(contain_tick["logical"]+1),
"containing_tick_to_Ready_apply_frozen_preparation_ms":(
 (tick_first[contain_tick["logical"]+1]["frozen_domain_ns"]-contain_tick["frozen_domain_ns"])/1e6
 if tick_first.get(contain_tick["logical"]+1,{}).get("accepted_revision")==applied["revision"] else None),
"target_transitions":rows,
"log_join_note":"A row may retain an earlier image. Its room_tick log belongs to image_tick_publication_origin_revision, not necessarily this row's revision. No ACK timestamp is assigned to the mere Tick admission or Ready acceptance frame.",
"ordering":"Ready seq4/5 cannot move ahead of earlier Tick seq3. Worker must execute/publish the predecessor, then execute first following Tick; source preserves exact prefix and one logical increment. Ordering alone does not mandate a multi-hundred-ms pause.",
"timing_limits":"frozen preparation times are persisted domain-clock values derived from matched Tick payload and immutable receipt expiry; wall-log stamps are post-WAL call stamps only, not exact monotonic ACK endpoints.",
"privacy":"No raw payloads, checksum values, gateway names, player/session IDs or credentials emitted.","formalDay35":False}
out=D/"sanitized-ready-cutoff-timeline-v2.json";assert not out.exists()
out.write_text(json.dumps(result,indent=2)+"\n")
print(json.dumps({"output":str(out),"sha256":hashlib.sha256(out.read_bytes()).hexdigest(),
"ready_accept":accept["revision"],"predecessor":{"logical":old["logical"],"sequence":old["sequence"]},
"predecessor_apply":old_apply["revision"],"first_containing_tick":{"logical":contain_tick["logical"],"sequence":contain_tick["sequence"],"revision":contain_row["revision"]},
"ready_apply":applied["revision"],"frozen_clock_deltas_ms":result["frozen_clock_deltas_ms"],"due_wait_upper_ms":result["scheduled_due"]["maximum_due_only_wait_from_Ready_accept_ms"],
"intervening_frames":result["intervening_frames"],
"selected_frame_shapes":result["selected_frame_shapes"],
"containing_tick_to_Ready_apply_frozen_preparation_ms":result["containing_tick_to_Ready_apply_frozen_preparation_ms"]},indent=2))

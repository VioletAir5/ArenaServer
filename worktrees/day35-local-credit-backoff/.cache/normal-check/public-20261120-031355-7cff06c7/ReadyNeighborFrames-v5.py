"""Bounded, sanitized closed-WAL adjacent-frame classification; no runtime imports."""
from pathlib import Path
import hashlib,json,struct,zlib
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
timeline=json.loads((D/"sanitized-ready-cutoff-timeline-v2.json").read_text())
upper_now=timeline["first_tick_containing_both_Ready"]["frozen_domain_ns"]
upper_wall=timeline["first_tick_containing_both_Ready"]["wall_ms"]//1000
targets={(r["canonical"]["room_id"],r["canonical"]["incarnation"]) for r in prior["requests"]}
assert len(targets)==1
room,inc=next(iter(targets));target_key=f"room-directory/room/{room}/{inc}"
W=Path(prior["wal"]["path"]);before=W.stat();digest=hashlib.sha256()
stored={};routes={};rows=[];last_core_revision=None;last_lease_clock_lower_bound=0;last_lease_revision=None
def compact(value):
    r=wire(value);im=wire(one(r,6,b""))
    inbox={}
    for raw in r.get(10,[]):
        inp=wire(raw);op=wire(one(inp,2,b""));seq=one(inp,1)
        inbox[seq]=(one(op,2),one(op,3))
    receipts={};receipt_expiries={}
    for raw in r.get(11,[]):
        v=wire(raw);receipts[one(v,2)]=bool(one(v,5));receipt_expiries[one(v,2)]=zz(one(v,4))
    # Owner/handoff bytes are kept private and emitted only as equality booleans.
    return {"logical":one(im,5),"physical":one(im,1),"cursor":one(im,3),
            "admitted":one(r,8),"inbox":inbox,"receipts":receipts,"receipt_expiries":receipt_expiries,
            "owner":one(r,4,b""),"epoch":one(r,5),"lifecycle":one(r,14),
            "handoff":one(r,13,b""),"size":len(value)}
with W.open("rb") as f:
    header=f.read(28);digest.update(header)
    assert header[:8]==b"ARLOBBY2" and zlib.crc32(header[:24])==U32(header[24:28])
    revision=U64(header[12:20]);cp=U32(header[20:24]);checkpoint=revision
    while True:
        h=f.read(24)
        if not h:break
        digest.update(h)
        assert len(h)==24 and zlib.crc32(h[:20])==U32(h[20:24])
        length=U32(h[4:8]);current=U64(h[8:16]);assert 0<length<=16*1024*1024
        payload=f.read(length);digest.update(payload)
        assert len(payload)==length and zlib.crc32(payload)==U32(h[16:20])
        assert current==(revision if cp else revision+1)
        pre_core=stored.get("authority/core");pre_meta=stored.get("authority/meta")
        n=U32(payload[:4]);p=4;seen=set();splices=0;deltas=[];replays=0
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
            if key.startswith("room-directory/replay/"):replays+=1
            if key.startswith("room-directory/room/"):
                old=routes.get(key)
                new=compact(value) if tag else None
                if new is None:routes.pop(key,None)
                else:routes[key]=new
                if 8924<=current<=8926:
                    if old is None or new is None:
                        deltas.append({"new_or_deleted":True,"target":key==target_key})
                    else:
                        added={k:v for k,v in new["inbox"].items() if k not in old["inbox"]}
                        applied=[k for k,v in new["receipts"].items() if v and not old["receipts"].get(k,False)]
                        item={"target":key==target_key,"image_advance":new["logical"]-old["logical"],
                              "physical_advance":new["physical"]-old["physical"],"cursor_advance":new["cursor"]-old["cursor"],
                              "admitted_advance":new["admitted"]-old["admitted"],
                              "added_Ticks":sum(v[0]==2 for v in added.values()),
                              "added_Ready":sum(v[0]==1 for v in added.values()),
                              "added_other":sum(v[0] not in (1,2) for v in added.values()),
                              "new_applied_receipts":len(applied),
                              "same_owner_epoch_lifecycle_handoff":all(old[k]==new[k] for k in ("owner","epoch","lifecycle","handoff")),
                              "old_receipts":len(old["receipts"]),"new_receipts":len(new["receipts"]),
                              "removed_receipts":len(set(old["receipts"])-set(new["receipts"])),
                              "maximum_removed_receipt_expiry_ns":max((old["receipt_expiries"][k] for k in set(old["receipts"])-set(new["receipts"])),default=None),
                              "encoded_record_bytes":new["size"]}
                        if item["target"]:
                            for k in ["logical","physical","cursor","admitted"]:
                                item["before_"+k]=old[k];item["after_"+k]=new[k]
                            item["before_inbox"]=[{"sequence":k,"kind":v[0],"logical":v[1]} for k,v in old["inbox"].items()]
                            item["after_inbox"]=[{"sequence":k,"kind":v[0],"logical":v[1]} for k,v in new["inbox"].items()]
                        deltas.append(item)
        assert p==len(payload) and splices=={b"KVTX":0,b"KVSP":1,b"KVDS":2}[h[:4]]
        if "authority/core" in seen:last_core_revision=current
        if "authority/meta" in seen and 8923<=current<=8926:
            old_transports={}
            for raw in wire(pre_meta or b"").get(8,[]):
                t=wire(raw);old_transports[(bytes(one(t,1,b"")),one(t,2))]=zz(one(t,7))
            for raw in wire(stored["authority/meta"]).get(8,[]):
                t=wire(raw);expiry=zz(one(t,7));key=(bytes(one(t,1,b"")),one(t,2))
                if expiry>old_transports.get(key,0) and expiry-1_000_000_000>last_lease_clock_lower_bound:
                    last_lease_clock_lower_bound=expiry-1_000_000_000
                    last_lease_revision=current
        if 8924<=current<=8926:
            core=wire(stored["authority/core"]);queue=wire(one(core,3,b""))
            clock=wire(one(queue,4,b""));metrics=wire(one(queue,9,b""))
            meta=wire(stored["authority/meta"]);registry=wire(one(core,2,b""))
            policy=wire(one(queue,2,b""));retention_ns=zz(one(policy,6))*1_000_000
            def compared(raw,skip):
                return {k:[x if isinstance(x,int) else bytes(x) for x in v] for k,v in wire(raw).items() if k not in skip}
            old_core=wire(pre_core) if pre_core else {}
            old_queue=one(old_core,3,b"")
            reclaim_deadlines=[zz(one(wire(one(wire(x),9,b"")),1))+retention_ns for x in queue.get(3,[]) if 9 in wire(x)]
            lower=max([zz(one(clock,1)),last_lease_clock_lower_bound]+[x["maximum_removed_receipt_expiry_ns"] for x in deltas if x.get("maximum_removed_receipt_expiry_ns") is not None])
            same_except_clock=(compared(pre_core,{3})==compared(stored["authority/core"],{3}) and
                               compared(old_queue,{4})==compared(one(core,3,b""),{4})) if pre_core else None
            rows.append({"revision":current,"encoded_WAL_payload_bytes":length,"mutation_count":n,
                         "core":"authority/core" in seen,"meta":"authority/meta" in seen,
                         "last_core_revision":last_core_revision,
                         "queue_last_now_ns":zz(one(clock,1)),
                         "latest_prior_transport_lease_renewal_revision":last_lease_revision,
                         "latest_prior_transport_lease_clock_lower_bound_ns":last_lease_clock_lower_bound,
                         "transport_lease_ms_bound_from_closed_spec":1000,
                         "frozen_now_lower_bound_from_clock_and_pruned_receipts_ns":lower,
                         "earliest_reclaim_deadline_ns":min(reclaim_deadlines,default=None),
                         "reclaims_due_at_frozen_lower_bound":sum(x<=lower for x in reclaim_deadlines),
                         "reclaims_due_at_later_Tick4_upper_bound":sum(x<=upper_now for x in reclaim_deadlines),
                         "Core_changed_top_fields":[k for k in sorted(set(wire(pre_core or b""))|set(core)) if compared(pre_core or b"",set()) .get(k)!=compared(stored["authority/core"],set()).get(k)],
                         "Queue_changed_fields":[k for k in sorted(set(wire(old_queue))|set(queue)) if compared(old_queue,set()).get(k)!=compared(one(core,3,b""),set()).get(k)],
                         "Queue_entries":len(queue.get(3,[])),
                         "Queue_preceding_entries":len(wire(old_queue).get(3,[])),
                         "Core_changed_only_queue_clock":("authority/core" in seen and same_except_clock),
                         "guard_at_later_Tick4_upper_clock":{
                           "any_registry_token_expired":any(zz(one(wire(x),3))<=upper_wall for x in registry.get(4,[])),
                           "any_registry_grace_expired":any(zz(one(wire(one(wire(one(wire(x),1,b"")),7,b"")),1))<=upper_now for x in registry.get(4,[]) if 7 in wire(one(wire(x),1,b""))),
                           "any_queue_reclaim_due":any(upper_now-zz(one(wire(one(wire(x),9,b"")),1))>=retention_ns for x in queue.get(3,[]) if 9 in wire(x)),
                           "any_transport_expired":any(zz(one(wire(x),7))<=upper_now for x in meta.get(8,[])),
                           "any_meta_receipt_expired":any(zz(one(wire(x),7))<=upper_now for x in meta.get(9,[])),
                           "any_pending_room_expired":any(zz(one(wire(x),5))<=upper_now for x in meta.get(11,[])),
                           "any_acknowledged_settlement_retention_due":any(one(wire(x),10)==4 and zz(one(wire(x),13))<=upper_now for x in meta.get(10,[]))
                         },
                         "queue_queued_metric":one(metrics,8),
                         "queue_queued_entry_count":sum(one(wire(one(wire(x),6,b"")),1)==0 for x in queue.get(3,[])),
                         "replay_writes":replays,"room_writes":len(deltas),
                         "image_advances":sum(bool(x.get("image_advance")) for x in deltas),
                         "same_room_Apply_plus_Tick":sum(bool(x.get("image_advance")) and x.get("added_Ticks",0)>0 for x in deltas),
                         "Tick_only":sum(not x.get("image_advance") and x.get("added_Ticks",0)>0 for x in deltas),
                         "Ready_added":sum(x.get("added_Ready",0) for x in deltas),
                         "other_added":sum(x.get("added_other",0) for x in deltas),
                         "receipts_only_pruned":sum(not x.get("image_advance") and x.get("removed_receipts",0)>0 and not x.get("added_Ticks") and not x.get("added_Ready") and not x.get("added_other") for x in deltas),
                         "target":[x for x in deltas if x["target"]],
                         "room_deltas":deltas})
        if cp:cp-=1
        revision=current
assert not cp and identity(before)==identity(W.stat()) and digest.hexdigest()==prior["wal"]["sha256"]
result={"scope":"closed retained WAL + exact startup transportLease1000ms; operation calls and ephemeral eligibility/caps/clock are not reconstructed",
        "source_commit":prior["source_commit"],"run":str(D),"wal_sha256":digest.hexdigest(),
        "prior_sha256":hashlib.sha256(prior_path.read_bytes()).hexdigest(),
        "decoder_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "wal_unchanged":True,"rows":rows,
        "privacy":"No other room IDs, player/session IDs, owner names, payloads or checksums emitted.",
        "formalDay35":False}
out=D/"sanitized-ready-neighbor-frames-v5.json";assert not out.exists()
out.write_text(json.dumps(result,indent=2)+"\n")
print(json.dumps({"output":str(out),"sha256":hashlib.sha256(out.read_bytes()).hexdigest(),
                  "rows":[{k:v for k,v in row.items() if k!="room_deltas"} for row in rows]},indent=2))

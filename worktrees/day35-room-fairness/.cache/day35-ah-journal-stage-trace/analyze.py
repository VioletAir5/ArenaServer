#!/usr/bin/env python3
"""Offline parser only. Does not launch, kill, or modify a native process."""
import argparse, collections, csv, json, math
from pathlib import Path
ap=argparse.ArgumentParser()
ap.add_argument("log",type=Path)
ap.add_argument("--pid",type=int,required=True)
ap.add_argument("--t0",type=int)
ap.add_argument("--t1",type=int)
ap.add_argument("--out",type=Path,required=True)
args=ap.parse_args()
schema=json.loads((Path(__file__).parent/"schema.json").read_text())
names={int(k):v for k,v in schema["kinds"].items()}
rows=[]; instances={}; headers=[]; footers=[]; issues=[]
def require(ok, message):
    if not ok: issues.append(message)
def keyvalues(line):
    result={}
    for word in line.split()[1:]:
        k,v=word.split("=",1); result[k]=int(v)
    return result
for line in args.log.read_text(errors="replace").splitlines():
    if line.startswith("D35_TRACE_HEADER "): headers.append(keyvalues(line))
    elif line.startswith("D35_TRACE_FOOTER "): footers.append(keyvalues(line))
    elif line.startswith("D35_JOURNAL "):
        fields=line.split(" ",8)
        if len(fields)!=9: issues.append("journal shape"); continue
        try:
            values=list(map(int,fields[1:8]))
            ident,api,state,closed,conflicts,rejected,io=values
            require(ident not in instances,"duplicate journal instance")
            instances[ident]={"id":ident,"api":api,"state":state,"closed":closed,
                "conflicts":conflicts,"rejected":rejected,"ioFailures":io,
                "directory":fields[8]}
        except ValueError: issues.append("journal nonnumeric")
    elif line.startswith("D35_ROW "):
        fields=line.split()
        if len(fields)!=14: issues.append("row must have EXACT14 raw fields"); continue
        try: row=list(map(int,fields[1:]))
        except ValueError: issues.append("row nonnumeric"); continue
        require(all(0<=n<=2**64-1 for n in row),"row unsigned overflow")
        rows.append(row)
require(len(headers)==1,"exactly one schema header required")
require(len(footers)==1,"exactly one footer required (normal return)")
if headers:
    require(headers[0].get("schema")==1 and headers[0].get("row_fields")==14,"schema mismatch")
    require(headers[0].get("memory_bytes",2**64)<32*1024*1024,"fixed Storage memory bound")
if footers:
    f=footers[0]
    require(f.get("schema")==1,"footer schema")
    require(f.get("rows")==len(rows),"ready row count mismatch")
    for key in ["overflow","errors","unready","unclosed"]:
        require(f.get(key)==0,"footer "+key)
    for key in ["barrier","physical_closed"]:
        require(f.get(key)==1,"footer "+key)
    require(f.get("pid")==args.pid,"footer foreign PID")
require(bool(instances),"missing journal instances")
for value in instances.values(): require(value["closed"]==1,"journal not physically closed")
jobs=collections.defaultdict(lambda:collections.defaultdict(list))
tx=collections.defaultdict(lambda:collections.defaultdict(list))
ah_tids=set(); disk_tids=collections.defaultdict(set)
wait_kinds={31,36}; phases={5,6,7,8,9,10}
for row in rows:
    kind,transaction,journal,job,rev,wb,we,cb,ce,pid,tid,a,b=row
    require(kind in names,"unknown kind")
    require(pid==args.pid and tid>0,"row foreign PID/invalid TID")
    require(we>=wb,"MONO reversed")
    require(ce>=cb,"THREAD_CPU reversed")
    if kind in wait_kinds: require(cb==0 and ce==0,"cross-thread wait CPU must be0")
    if kind<30:
        require(transaction>0,"AH row transaction missing")
        ah_tids.add(tid); tx[transaction][kind].append(row)
    else:
        require(journal in instances and job>0,"journal row identity missing")
        jobs[(journal,job)][kind].append(row)
        if kind in {32,33,34,35,38,39}: disk_tids[journal].add(tid)
require(len(ah_tids)==1,"AH must have one actual owner TID")
for ident,tids in disk_tids.items(): require(len(tids)==1,f"journal {ident} disk TID changed")
def one(group,kind):
    values=group.get(kind,[])
    require(len(values)==1,f"expected1 {names[kind]}, got {len(values)}")
    return values[0] if len(values)==1 else None
for key,group in jobs.items():
    enq=one(group,30); queue=one(group,31); outcome=one(group,38)
    delivery=one(group,36); delivered=one(group,37)
    if not enq: continue
    for values in group.values():
        for r in values:
            require(r[1:5]==enq[1:5],"journal transaction/revision association mismatch")
    if queue: require(queue[5]==enq[6],"queue does not start at actual successful enqueue")
    if outcome and outcome[11]==0:
        for kind in [32,33,34,35]: one(group,kind)
    if delivery and delivered:
        require(delivery[6]<=delivered[5],"delivery start ordering")
    for a,b in [(32,39),(32,33),(39,33),(33,34),(34,35),(35,38)]:
        if group.get(a) and group.get(b):
            require(group[a][-1][6]<=group[b][0][5],"journal stages overlap/reversed")
    if enq[1]:
        stores=tx[enq[1]].get(14,[])
        require(len(stores)==1,"AH queued transaction must have exact API store point")
        if len(stores)==1:
            require(stores[0][11]==instances[key[0]]["api"],"AH API/journal State bridge mismatch")
            require(stores[0][4]==enq[4]+1,"AH next/J expected revision mismatch")
    if outcome and outcome[11]==0 and enq[1]:
        canonical=tx[enq[1]].get(16,[])
        callbacks=tx[enq[1]].get(11,[])
        # Journal success does not guarantee canonical publish: keep failures visible.
        if canonical and callbacks:
            require(callbacks[0][5]<=canonical[0][5]<=callbacks[0][6],"canonical point outside ACK callback")
for ident,group in tx.items():
    wholes=group.get(1,[])
    if not wholes: continue # Bootstrap enters admit without transact.
    whole=one(group,1)
    if not whole: continue
    parts=[r for kind in phases for r in group.get(kind,[])]
    for r in parts:
        require(r[10]==whole[10],"AH phase foreign owner thread")
        require(whole[5]<=r[5]<=r[6]<=whole[6],"AH phase outside complete transact")
    parts.sort(key=lambda r:r[5])
    for a,b in zip(parts,parts[1:]): require(a[6]<=b[5],"AH disjoint phases overlap")
    require(sum(r[8]-r[7] for r in parts)<=whole[8]-whole[7],"AH phase CPU exceeds whole CPU")
    for r in group.get(10,[]): require(r[12]==0,"admit had nested context; cannot interpret pure-submit")
def inside(r):
    return (args.t0 is None or r[5]>=args.t0) and (args.t1 is None or r[6]<=args.t1)
def stats(values):
    values=sorted(values)
    if not values: return {"count":0}
    return {"count":len(values),"sum_ns":sum(values),"max_ns":max(values),
        "p50_ns":values[math.ceil(len(values)*.5)-1],
        "p99_ns":values[math.ceil(len(values)*.99)-1]}
phase={}
for kind,name in names.items():
    selected=[r for r in rows if r[0]==kind and inside(r)]
    phase[name]={"wall":stats([r[6]-r[5] for r in selected]),
                 "cpu":stats([r[8]-r[7] for r in selected])}
links=[]
for (journal,job),group in jobs.items():
    if not group.get(30): continue
    enq=group[30][0]
    if not enq[1]: continue
    t=tx[enq[1]]
    get=lambda g,k: g.get(k,[None])[0]
    sync=get(group,34); delivery=get(group,36); callback=get(t,11); canon=get(t,16)
    if sync and delivery and callback:
        links.append({"transaction":enq[1],"journal":journal,"job":job,
          "expected_revision":enq[4],"sync_end":sync[6],"deliver_post":delivery[5],
          "posted_entry":delivery[6],"ah_callback_entry":callback[5],
          "canonical_schedule_upper":canon[5] if canon else None,
          "sync_to_post_ns":delivery[5]-sync[6],
          "post_to_entry_ns":delivery[6]-delivery[5],
          "sync_to_ah_entry_ns":callback[5]-sync[6],
          "ah_entry_to_canonical_upper_ns":canon[5]-callback[5] if canon else None})
summary={"trace_valid":not issues,"issues":issues,"schema":1,"row_fields":14,
 "pid":args.pid,"owner_tid":next(iter(ah_tids)) if len(ah_tids)==1 else None,
 "disk_tids":{k:sorted(v) for k,v in disk_tids.items()},
 "rows":len(rows),"journal_jobs":len(jobs),"transactions":len(tx),
 "interval":{"t0":args.t0,"t1":args.t1,"selection":"fully-contained spans only"},
 "instances":list(instances.values()),"phases":phase,
 "business_slo":"not evaluated by this diagnostic parser; preserve original gate result",
 "inclusive_spans":["ah_callback_tail_inclusive","journal_deliver_inclusive"],
 "interpretation":"CPU phase shares only against same THREAD_CPU whole; no CPU/MONO percentage."}
args.out.mkdir(exist_ok=True,parents=True)
(args.out/"trace-analysis.json").write_text(json.dumps(summary,indent=2)+"\n")
for filename,values in [("journal-instances.csv",list(instances.values())),("ah-journal-links.csv",links)]:
    if values:
        with (args.out/filename).open("w",newline="") as f:
            w=csv.DictWriter(f,fieldnames=list(values[0]));w.writeheader();w.writerows(values)
print(json.dumps({"trace_valid":not issues,"rows":len(rows),"issues":issues[:20]}))
raise SystemExit(0 if not issues else 2)

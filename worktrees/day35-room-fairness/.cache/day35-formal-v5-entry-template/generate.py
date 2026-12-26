#!/usr/bin/env python3
"""Freeze only a supplied REAL future Release closure; never build or run native work."""
from pathlib import Path
import argparse,hashlib,json,re,subprocess
R=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness");C=Path(__file__).resolve().parent
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=argparse.ArgumentParser();a.add_argument("--commit",required=True);a.add_argument("--product-build",required=True,type=Path);args=a.parse_args()
plan=json.loads((C/"plan.json").read_text())
assert re.fullmatch(r"[0-9a-f]{40}",args.commit)
assert plan["target_commit"] is None,"already activated; preserve this frozen plan"
assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=R,text=True).strip()==args.commit
assert not subprocess.check_output(["git","status","--porcelain"],cwd=R,text=True).strip()
ep=args.product_build.resolve()/"evidence.json";built=json.loads(ep.read_text())
assert built["status"]=="BUILT_NOT_RUN" and built["source_commit"]==args.commit and built["source_stable"]
assert not built.get("diagnostic_only",False)
for f,v in plan["prepared_files"].items():assert sha(C/f)==v,f
rec=next(x for x in built["commands"] if x["label"]=="link-managed")
objects=[x for x in rec["argv"] if x.endswith(".o")];assert len(objects)==1,objects
co=[x for x in rec["argv"] if x.endswith("/libarena_lobby_room_coordinator.a")]
worker=[x for x in rec["argv"] if x.endswith("/libarena_room_worker.a")]
assert len(co)==len(worker)==1
tracked={}
for group in ["dependencies","artifacts","map_LOAD_SHA","DSOs"]:
 for f,v in built[group].items():assert sha(f)==v,f;tracked[f]=v
assert sha(built["ELF"])==built["ELF_sha"]
tracked[str(ep)]=sha(ep)
for f in [plan["release_parent"],plan["collector"]]:tracked[f]=sha(f)
plan.update(target_commit=args.commit,postfix_evidence=str(ep),immutable_files=tracked,expected_fix_source_sha={},
 original_helper_object=objects[0],current_co_archive=co[0],original_worker_archive=worker[0],
 phase="FORMAL_V5_EXACT_REAL_CLOSURE_FROZEN_NOT_BUILT_NOT_RUN",source_stable=True,
 supplied_actual_product_build=str(ep.parent),external_guard_seconds=300)
(C/"plan.json").write_text(json.dumps(plan,indent=2)+"\n")
print(json.dumps({"phase":plan["phase"],"target_commit":args.commit,"plan_sha":sha(C/"plan.json"),"product_evidence":str(ep),"no_native_build_or_run":True}),flush=True)

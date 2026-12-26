#!/usr/bin/env python3
"""Freeze a reviewed source pin only; never compile or run native code."""
from pathlib import Path
import argparse,hashlib,json,re,subprocess
R=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness");C=Path(__file__).resolve().parent
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=argparse.ArgumentParser();a.add_argument("--commit",required=True);args=a.parse_args()
p=C/"plan.json";plan=json.loads(p.read_text())
assert re.fullmatch(r"[0-9a-f]{40}",args.commit),"exact local commit required"
assert plan["target_commit"] in [None,args.commit],"different pin already frozen"
assert subprocess.check_output(["git","rev-parse","--verify",args.commit+"^{commit}"],cwd=R,text=True).strip()==args.commit
assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=R,text=True).strip()==args.commit
assert not subprocess.check_output(["git","status","--porcelain"],cwd=R,text=True).strip(),"primary worktree must be clean"
delta=set(subprocess.check_output(["git","diff","--name-only",plan["base_commit"],args.commit],cwd=R,text=True).splitlines())
assert delta==set(plan["allowed_source_delta"]),delta
for f,v in plan["expected_fix_source_sha"].items():assert sha(R/f)==v,f
assert sha(C/"RoomMigration.candidate.cpp")==plan["expected_fix_source_sha"][plan["source_path"]]
for f,v in plan["prepared_files"].items():assert sha(C/f)==v,f
for f,v in plan["immutable_files"].items():assert sha(f)==v,f
plan.update(target_commit=args.commit,phase="CACHE_FROZEN_RELEASE_ONLY_NOT_BUILT_NOT_RUN",activation_proof={"clean_primary":True,"exact_two_file_delta":sorted(delta),"no_native_build_or_run":True})
p.write_text(json.dumps(plan,indent=2)+"\n")
print(json.dumps({"status":plan["phase"],"target_commit":args.commit,"plan_sha256":sha(p),"cache":str(C)}),flush=True)

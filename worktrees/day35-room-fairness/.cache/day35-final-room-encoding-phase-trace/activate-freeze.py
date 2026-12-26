#!/usr/bin/env python3
"""Freeze the reviewed schema4 draft against real committed Release artifacts."""
from pathlib import Path
import argparse,hashlib,json,subprocess
C=Path(__file__).resolve().parent;R=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness")
a=argparse.ArgumentParser();a.add_argument("--commit",required=True);a.add_argument("--release-build",type=Path,required=True);args=a.parse_args()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert not (C/"plan.json").exists(),"preserve prior frozen activation"
p=json.loads((C/"plan-template.json").read_text());b=args.release_build.resolve()
assert b.is_dir() and (b/"evidence.json").is_file(),"actual Release build required"
e=json.loads((b/"evidence.json").read_text())
assert e["status"]=="BUILT_NOT_RUN" and e["source_commit"]==args.commit
assert e["source_stable"] and Path(e["ELF"]).is_file() and sha(e["ELF"])==e["ELF_sha"]
assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=R,text=True).strip()==args.commit
assert not subprocess.check_output(["git","status","--porcelain"],cwd=R,text=True).strip()
for n,h in p["expected_fix_source_sha"].items():assert sha(R/n)==h,n
assert sha(C/"RoomMigration.candidate.cpp")==p["expected_fix_source_sha"]["services/lobby/src/RoomMigration.cpp"]
archives=[Path(n) for n in e["artifacts"] if n.endswith("/libarena_lobby_migration.a")]
assert len(archives)==1 and archives[0].is_file()
assert subprocess.check_output(["ar","t",str(archives[0])],text=True).splitlines()==["RoomDirectory.cpp.o","RoomMigration.cpp.o"]
p.update(phase="SCHEMA4_FROZEN_NOT_COMPILED_NOT_RUN",base_commit=args.commit,target_commit=args.commit,original_build=str(b),original_migration_archive=str(archives[0]),source_candidate_sha=sha(C/"RoomMigration.candidate.cpp"))
p["immutable_files"]={**e["dependencies"],**e["map_LOAD_SHA"],**e["artifacts"],**e["DSOs"]}
files=["RoomMigration.candidate.cpp","RoomMigration.parent-trace.cpp","RoomMigration.instrumented.cpp","product-instrumentation.patch","parent-trace-merge.patch","build.py","supervise-smoke.py","activate-freeze.py","plan-template.json"]
p["prepared_files"]={n:sha(C/n) for n in files}
(C/"plan.json").write_text(json.dumps(p,indent=2)+"\n")
print(json.dumps({"state":p["phase"],"commit":args.commit,"release_build":str(b),"plan_sha":sha(C/"plan.json")}))

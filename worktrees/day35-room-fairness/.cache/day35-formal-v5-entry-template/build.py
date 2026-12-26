#!/usr/bin/env python3
"""Compile exactly one hot-harness TU; relink actual postfix closure. No native run."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,shlex,subprocess,traceback
R=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness");C=Path(__file__).resolve().parent
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=argparse.ArgumentParser();a.add_argument("--commit",required=True);a.add_argument("--profile",choices=["formal"],default="formal");args=a.parse_args()
plan=json.loads((C/"plan.json").read_text());assert plan["target_commit"] and plan["postfix_evidence"], "future actual product closure not activated";old=json.loads(Path(plan["postfix_evidence"]).read_text());parent=json.loads(Path(plan["release_parent"]).read_text())
O=C/("build-"+args.profile+"-"+datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S"));O.mkdir()
E={"status":"PREFLIGHT","source_commit":args.commit,"profile":args.profile,"formal_slo":False,"business_run":False,"commands":[]}
def save():(O/"evidence.json").write_text(json.dumps(E,indent=2)+"\n")
def stable():
 assert args.commit==plan["target_commit"]
 assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=R,text=True).strip()==args.commit
 assert not subprocess.check_output(["git","status","--porcelain"],cwd=R,text=True).strip()
 for p,v in plan["immutable_files"].items():assert sha(p)==v,p
 for p,v in plan["expected_fix_source_sha"].items():assert sha(R/p)==v,p
 for p,v in plan["prepared_files"].items():assert sha(C/p)==v,p
 assert not any(os.environ.get(k) for k in ["LD_PRELOAD","LD_AUDIT","ARENA_CLOCKSHIM","CLOCKSHIM"])
def call(label,argv,cwd=R):
 with (O/(label+".log")).open("w") as log:
  p=subprocess.Popen(list(map(str,argv)),cwd=cwd,stdout=log,stderr=subprocess.STDOUT)
  rec={"label":label,"pid":p.pid,"argv":list(map(str,argv)),"cwd":str(cwd)};E["commands"].append(rec);save();print(json.dumps(rec),flush=True)
  rec["rc"]=p.wait();rec["pid_gone"]=not Path("/proc",str(p.pid)).exists()
 save();assert rec["rc"]==0,(label,rec["rc"])
try:
 stable();assert old["status"]=="BUILT_NOT_RUN" and old["source_commit"]==args.commit
 origin=parent["fresh_compile_commands"][-1];command=origin[:]
 assert "manual2s.cpp" in command[command.index("-c")+1]
 obj=O/"managed-hot.o";dep=O/"managed-hot.o.d"
 command[command.index("-c")+1]=str(C/"managed-hot-entry.cpp");command[command.index("-o")+1]=str(obj)
 if "-MF" in command:command[command.index("-MF")+1]=str(dep)
 else:command += ["-MD","-MF",str(dep)]
 command += ["-DARENA_FORMAL_ENTRY="+("1" if args.profile=="formal" else "0"),"-I"+str(Path(plan["collector"]).parent)]
 assert "-O3" in command and "-DNDEBUG" in command and "-std=gnu++23" in command
 assert not any("-fsanitize" in x or "--wrap" in x for x in command)
 call("compile-hot",command)
 rec=next(c for c in old["commands"] if c["label"]=="link-managed");link=rec["argv"][:]
 oldobj=plan["original_helper_object"];assert link.count(oldobj)==1
 assert link.count(plan["current_co_archive"])==link.count(plan["original_worker_archive"])==1
 link=[str(obj) if x==oldobj else x for x in link];elf=O/"managed-entry";link[link.index("-o")+1]=str(elf)
 link=[x for x in link if not x.startswith("-Wl,-Map=")]+["-Wl,-Map="+str(O/"managed.map")]
 assert not any("gtest" in x or "--wrap" in x or "-fsanitize" in x for x in link)
 call("link-managed",link,Path(rec["cwd"]))
 deps={}
 for name in shlex.split(dep.read_text().replace("\\\n"," ").split(":",1)[1]):
  p=Path(name);p=p if p.is_absolute() else R/p;deps[str(p.resolve())]=sha(p)
 text=(O/"managed.map").read_text()
 assert plan["current_co_archive"]+"(RoomCoordinator.cpp.o)" in text
 assert plan["original_worker_archive"]+"(RoomWorker.cpp.o)" in text
 assert "libarena_auth.a(JwtTokens.cpp.o)" in text and "libarena_lobby_service.a(" not in text
 assert oldobj not in text
 loads={}
 for line in text.splitlines():
  if line.startswith("LOAD "):
   p=Path(line[5:].strip());p=p if p.is_absolute() else Path(rec["cwd"])/p
   if p.is_file():loads[str(p.resolve())]=sha(p)
 expected={p:v for p,v in old["map_LOAD_SHA"].items() if p!=oldobj};expected[str(obj.resolve())]=sha(obj)
 assert loads==expected,"actual linker LOAD closure changed beyond hot TU"
 ldd=subprocess.check_output(["ldd",str(elf)],text=True);(O/"ldd.txt").write_text(ldd);assert "not found" not in ldd
 dsos={str(Path(t).resolve()):sha(Path(t).resolve()) for t in ldd.split() if t.startswith("/") and Path(t).is_file()}
 assert dsos==old["DSOs"],"actual runtime DSO closure changed"
 stable()
 E.update(status="BUILT_NOT_RUN",ELF=str(elf),ELF_sha=sha(elf),fresh_TU_count=1,dependencies=deps,map_LOAD_SHA=loads,DSOs=dsos,
  artifacts={str(p):sha(p) for p in [obj,dep,elf,O/"managed.map",O/"ldd.txt"]},source_stable=True,worker_recompiled=False,co_recompiled=False,
  plan_sha=sha(C/"plan.json"),postfix_evidence=plan["postfix_evidence"],prepared_files=plan["prepared_files"])
except Exception as ex:
 E.update(status="BUILD_GAP_PRESERVED",error=repr(ex));(O/"error.log").write_text(traceback.format_exc())
finally:save();print(json.dumps({"status":E["status"],"out":str(O),"error":E.get("error")}),flush=True)
raise SystemExit(0 if E["status"]=="BUILT_NOT_RUN" else 1)

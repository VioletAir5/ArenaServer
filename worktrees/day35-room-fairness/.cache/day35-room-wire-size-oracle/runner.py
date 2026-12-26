#!/usr/bin/env python3
"""Explicit build OR run of a private property oracle. Never a server/SLO benchmark."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,shlex,subprocess,traceback
C=Path(__file__).resolve().parent
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=argparse.ArgumentParser();a.add_argument("stage",choices=["build","run"]);a.add_argument("--build-dir",type=Path);args=a.parse_args()
plan=json.loads((C/"plan.json").read_text())
O=C/(args.stage+"-"+datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S"));O.mkdir()
E={"status":"PREFLIGHT","diagnostic_only":True,"full_flow":False,"performance_slo":False,"commands":[]}
def save():(O/"evidence.json").write_text(json.dumps(E,indent=2)+"\n")
def stable():
 assert plan["candidate_source_sha"],"candidate final source SHA/root review pin pending"
 assert sha(plan["candidate_source"])==plan["candidate_source_sha"]
 assert sha(plan["probe_source"])==plan["probe_source_sha"]
 assert sha(C/"runner.py")==plan["runner_sha"]
 for p,v in plan["immutable_inputs"].items():assert sha(p)==v,p
 assert not any(os.environ.get(k) for k in ["LD_PRELOAD","LD_AUDIT","ARENA_CLOCKSHIM","CLOCKSHIM"])
def call(label,argv,cwd,timeout=None):
 with (O/(label+".log")).open("w") as log:
  rec={"label":label,"argv":list(map(str,argv)),"cwd":str(cwd)};E["commands"].append(rec);save()
  result=subprocess.run(rec["argv"],cwd=cwd,stdout=log,stderr=subprocess.STDOUT,timeout=timeout)
  rec["rc"]=result.returncode
 save();assert rec["rc"]==0,(label,rec["rc"])
try:
 stable();E.update(candidate_source_sha=plan["candidate_source_sha"],probe_source_sha=plan["probe_source_sha"],plan_sha=sha(C/"plan.json"))
 if args.stage=="build":
  origin=plan["compile_origin"];command=origin[:];obj=O/"wire-size-oracle.o";dep=O/"wire-size-oracle.o.d"
  command[command.index("-c")+1]=plan["probe_source"];command[command.index("-o")+1]=str(obj)
  if "-MF" in command:command[command.index("-MF")+1]=str(dep)
  else:command += ["-MD","-MF",str(dep)]
  assert all(x in command for x in ["-O3","-DNDEBUG","-std=gnu++23"])
  assert not any("sanitize" in x or "--wrap" in x or "gtest" in x for x in command)
  call("compile-private-oracle",command,plan["authoritative_root"])
  old=plan["link_origin"];link=old["argv"][:];helper=plan["replaced_helper_object"]
  assert link.count(helper)==1
  link=[str(obj) if x==helper else x for x in link];elf=O/"wire-size-oracle"
  link[link.index("-o")+1]=str(elf)
  link=[x for x in link if not x.startswith("-Wl,-Map=")]+["-Wl,-Map="+str(O/"oracle.map")]
  assert not any("sanitize" in x or "--wrap" in x or "gtest" in x or "whole-archive" in x for x in link)
  call("link-private-oracle",link,old["cwd"])
  text=(O/"oracle.map").read_text()
  assert plan["migration_archive"]+"(RoomDirectory.cpp.o)" in text
  assert ".a(RoomMigration.cpp.o)" not in text,"old Migration member was extracted"
  assert helper not in text
  deps={}
  for name in shlex.split(dep.read_text().replace("\\\n"," ").split(":",1)[1]):
   q=Path(name);q=q if q.is_absolute() else Path(plan["authoritative_root"])/q;deps[str(q.resolve())]=sha(q)
  loads={}
  for line in text.splitlines():
   if line.startswith("LOAD "):
    q=Path(line[5:].strip());q=q if q.is_absolute() else Path(old["cwd"])/q
    if q.is_file():loads[str(q.resolve())]=sha(q)
  expected={p:v for p,v in plan["baseline_map_LOAD_SHA"].items() if p!=helper};expected[str(obj.resolve())]=sha(obj)
  assert loads==expected,"actual link resource closure changed beyond helper-to-oracle object"
  ldd=subprocess.check_output(["ldd",str(elf)],text=True);(O/"ldd.txt").write_text(ldd);assert "not found" not in ldd
  dsos={str(Path(t).resolve()):sha(Path(t).resolve()) for t in ldd.split() if t.startswith("/") and Path(t).is_file()}
  assert not any(v in p for p in dsos for v in ["libasan","libubsan","libtsan"])
  stable();E.update(status="PRIVATE_ORACLE_BUILT_NOT_RUN",ELF=str(elf),dependencies=deps,map_LOAD_SHA=loads,DSOs=dsos,
    artifacts={str(p):sha(p) for p in [obj,dep,elf,O/"oracle.map",O/"ldd.txt"]},old_Migration_member_extracted=False,real_Directory_member_extracted=True)
 else:
  assert args.build_dir;built=json.loads((args.build_dir/"evidence.json").read_text())
  assert built["status"]=="PRIVATE_ORACLE_BUILT_NOT_RUN" and built["candidate_source_sha"]==plan["candidate_source_sha"] and built["probe_source_sha"]==plan["probe_source_sha"]
  assert built["plan_sha"]==sha(C/"plan.json")
  for group in ["dependencies","map_LOAD_SHA","DSOs","artifacts"]:
   for p,v in built[group].items():assert sha(p)==v,p
  call("private-property-oracle",[built["ELF"]],C,60)
  text=(O/"private-property-oracle.log").read_text()
  assert text.count("WIRE_ORACLE_RESULT valid_random=1024 ")==1
  assert "performance_slo=0" in text and "full_flow=0" in text
  stable();E.update(status="PRIVATE_PROPERTY_ORACLE_PASS_NOT_SLO",build=str(args.build_dir),log_sha=sha(O/"private-property-oracle.log"))
except Exception as error:
 E.update(status="PRIVATE_ORACLE_GAP_PRESERVED",error=repr(error));(O/"error.log").write_text(traceback.format_exc())
finally:save();print(json.dumps({"status":E["status"],"out":str(O),"error":E.get("error")}),flush=True)
raise SystemExit(0 if E["status"] in ["PRIVATE_ORACLE_BUILT_NOT_RUN","PRIVATE_PROPERTY_ORACLE_PASS_NOT_SLO"] else 1)

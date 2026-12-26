#!/usr/bin/env python3
"""One-TU cache rebuild. Does not run business code."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,shlex,shutil,subprocess,traceback,re
R=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness")
C=Path(__file__).resolve().parent
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=argparse.ArgumentParser();a.add_argument("--commit",required=True);args=a.parse_args()
plan=json.loads((C/"plan.json").read_text())
O=C/("build-"+datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S"));O.mkdir()
E={"status":"PREFLIGHT","source_commit":args.commit,"formal_slo":False,"business_run":False,"commands":[]}
def save():(O/"evidence.json").write_text(json.dumps(E,indent=2)+"\n")
def call(label,argv,cwd=R):
 with (O/(label+".log")).open("w") as log:
  p=subprocess.Popen(list(map(str,argv)),cwd=cwd,stdout=log,stderr=subprocess.STDOUT)
  rec={"label":label,"pid":p.pid,"argv":list(map(str,argv)),"cwd":str(cwd)};E["commands"].append(rec);save();print(json.dumps(rec),flush=True)
  rec["rc"]=p.wait();rec["pid_gone"]=not Path("/proc",str(p.pid)).exists()
 save();assert rec["rc"]==0,(label,rec["rc"])
def stable():
 assert args.commit==plan["target_commit"],"unapproved commit pin"
 assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=R,text=True).strip()==args.commit
 assert not subprocess.check_output(["git","status","--porcelain"],cwd=R,text=True).strip()
 delta=set(subprocess.check_output(["git","diff","--name-only",plan["base_commit"],args.commit],cwd=R,text=True).splitlines())
 assert delta==set(plan["allowed_source_delta"]),delta
 for p,v in plan["expected_fix_source_sha"].items():assert sha(R/p)==v,p
 for p,v in plan["immutable_files"].items():assert sha(p)==v,p
 for p,v in plan["prepared_files"].items():assert sha(C/p)==v,p
 proof=plan["header_comment_proof"];before=subprocess.check_output(["git","show",plan["base_commit"]+":"+proof["path"]],cwd=R)
 assert hashlib.sha256(before).hexdigest()==proof["old_sha"]
 assert before.replace(proof["old_comment"].encode(),proof["new_comment"].encode())==(R/proof["path"]).read_bytes()
 assert not os.environ.get("LD_PRELOAD") and not os.environ.get("LD_AUDIT")
try:
 old=json.loads((Path(plan["original_build"])/"evidence.json").read_text())
 audit={"map_LOAD_SHA":old["map_LOAD_SHA"]}
 parent=json.loads(Path(plan["release_parent"]).read_text())
 stable();assert old["status"]=="BUILT_NOT_RUN"
 E["immutable_before"]=plan["immutable_files"];E["plan_sha"]=sha(C/"plan.json")
 origin=next(c for c in parent["fresh_compile_commands"] if Path(c[c.index("-c")+1]).name=="LobbyAuthority.cpp")
 command=origin[:];obj=O/"LobbyAuthority.cpp.o";dep=O/"LobbyAuthority.cpp.o.d"
 command[command.index("-c")+1]=str(R/"services/lobby/src/LobbyAuthority.cpp")
 command[command.index("-o")+1]=str(obj)
 if "-MF" in command:command[command.index("-MF")+1]=str(dep)
 else:command+=["-MD","-MF",str(dep)]
 assert "-O3" in command and "-DNDEBUG" in command and "-std=gnu++23" in command
 assert not any("-fsanitize" in x or "--wrap" in x for x in command)
 E["fresh_source_before"]=sha(R/"services/lobby/src/LobbyAuthority.cpp")
 call("compile-AH",command)
 olda=Path(plan["original_ah_archive"]);newa=O/olda.name
 members=subprocess.check_output(["ar","t",str(olda)],text=True).splitlines()
 assert members==["LobbyAuthority.cpp.o"],members
 shutil.copyfile(olda,newa);call("archive-AH",["ar","r",str(newa),str(obj)]);call("index-AH",["ranlib",str(newa)])
 assert subprocess.check_output(["ar","t",str(newa)],text=True).splitlines()==members
 linkrec=next(c for c in old["commands"] if c["label"]=="link-managed")
 link=linkrec["argv"][:]
 assert link.count(str(olda))==1 and link.count(plan["original_helper_object"])==1 and link.count(plan["original_worker_archive"])==1
 link=[str(newa) if x==str(olda) else x for x in link]
 elf=O/"managed-entry";link[link.index("-o")+1]=str(elf)
 link=[x for x in link if not x.startswith("-Wl,-Map=")]+["-Wl,-Map="+str(O/"managed.map")]
 assert not any("gtest" in x or "--wrap" in x or "-fsanitize" in x for x in link)
 call("link-managed",link,Path(linkrec["cwd"]))
 deps={}
 for name in shlex.split(dep.read_text().replace("\\\n"," ").split(":",1)[1]):
  p=Path(name);p=p if p.is_absolute() else R/p;deps[str(p.resolve())]=sha(p)
 maptext=(O/"managed.map").read_text()
 assert str(newa)+"(LobbyAuthority.cpp.o)" in maptext
 assert str(olda)+"(" not in maptext
 assert plan["original_worker_archive"]+"(RoomWorker.cpp.o)" in maptext
 assert plan["current_co_archive"]+"(RoomCoordinator.cpp.o)" in maptext
 assert "libarena_auth.a(JwtTokens.cpp.o)" in maptext and "libarena_lobby_service.a(" not in maptext
 loads={}
 for line in maptext.splitlines():
  if line.startswith("LOAD "):
   p=Path(line[5:].strip());p=p if p.is_absolute() else Path(linkrec["cwd"])/p
   if p.is_file():loads[str(p.resolve())]=sha(p)
 for p,v in audit["map_LOAD_SHA"].items():
  if p!=str(olda):assert loads.get(p)==v,("unexpected link resource change",p)
 ldd=subprocess.check_output(["ldd",str(elf)],text=True);(O/"ldd.txt").write_text(ldd)
 assert "not found" not in ldd
 dsos={}
 for token in ldd.split():
  if token.startswith("/") and Path(token).is_file():dsos[str(Path(token).resolve())]=sha(Path(token).resolve())
 assert not any(x in p for p in dsos for x in ["libasan","libubsan","libtsan"])
 original_dsos={}
 original_ldd=subprocess.check_output(["ldd",old["ELF"]],text=True)
 for token in original_ldd.split():
  if token.startswith("/") and Path(token).is_file():original_dsos[str(Path(token).resolve())]=sha(Path(token).resolve())
 assert dsos==original_dsos,"runtime DSO set changed"
 stable()
 E.update(status="BUILT_NOT_RUN",ELF=str(elf),ELF_sha=sha(elf),fresh_TU_count=1,
          dependencies=deps,map_LOAD_SHA=loads,DSOs=dsos,
          artifacts={str(p):sha(p) for p in [obj,dep,newa,elf,O/"managed.map"]},
          immutable_after=plan["immutable_files"],source_stable=True,
          helper_recompiled=False,worker_recompiled=False,co_recompiled=False,profile="smoke",plan_sha=sha(C/"plan.json"),prepared_files=plan["prepared_files"],header_comment_proof=plan["header_comment_proof"],actual_AH_archive_link_occurrences=link.count(str(newa)))
except Exception as ex:
 E.update(status="BUILD_GAP_PRESERVED",error=repr(ex));(O/"error.log").write_text(traceback.format_exc())
finally:save();print(json.dumps({"status":E["status"],"out":str(O),"error":E.get("error")}),flush=True)
raise SystemExit(0 if E["status"]=="BUILT_NOT_RUN" else 1)

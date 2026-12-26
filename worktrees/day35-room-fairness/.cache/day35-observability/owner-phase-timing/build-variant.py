from pathlib import Path
import json,subprocess,hashlib,shlex,time,datetime,os,signal,sys
root=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness")
cache=Path(__file__).resolve().parent
parent=root/".cache/release66-diagnostic/release66-20261106-005457"
co128=root/".cache/release66-diagnostic/co128-20261106-011732"
prior=json.loads((parent/"build-audit.json").read_text())
pmeta=json.loads((parent/"evidence.json").read_text())
plan=json.loads((cache/"plan.json").read_text())
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
resume=len(sys.argv)>1
out=Path(sys.argv[1]) if resume else cache/("build-"+datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S"))
if not resume:out.mkdir()
e={"state":"STARTED_BUILD_ONLY","out":str(out),"commands":[],"forced":False,"formal_slo":False,
   "profile_run":False,"source_commit":subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip(),
   "plan_sha":sha(cache/"plan.json"),"parent_audit_sha":sha(parent/"build-audit.json"),
   "source_scope":"cache2productCPP overrides+existingCo128helper; original55TU archives unchanged"}
if resume:
 previous=json.loads((out/"evidence.json").read_text())
 assert previous["state"]=="BUILD_SETUP_FAILURE_NOT_PRODUCT_RED"
 (out/"first-evidence.json").write_text(json.dumps(previous,indent=2)+"\n")
 e["commands"]=previous["commands"]
 e["prior_setup_failure"]=previous.get("error")
 e["reused_successful_compilations"]=[]
def save():(out/"evidence.json").write_text(json.dumps(e,indent=2)+"\n")
def stable():
 assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip()=="66a26858dd4a14df23fe5bf37a4d9c17e14be28a"
 assert not subprocess.check_output(["git","status","--porcelain"],cwd=root,text=True)
 for f,v in plan["sourceSha256"].items():assert sha(root/f)==v,f
 for f,v in plan["artifacts"].items():assert sha(cache/f)==v,f
 for k in ("libraries","dependencies","external","binaries"):
  assert all(sha(f)==v for f,v in prior[k].items()),k
 for row in prior["translation_units"]:
  assert sha(row["source"])==row["source_sha"] and sha(row["object"])==row["object_sha"] and sha(row["dependency_file"])==row["dependency_sha"],row["source"]
def run(label,args,cwd=root,timeout=180):
 start=time.monotonic()
 with (out/(label+".log")).open("w") as log:
  child=subprocess.Popen(args,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  print(json.dumps({"label":label,"pid":child.pid,"out":str(out)}),flush=True)
  try:rc=child.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   e["forced"]=True;os.killpg(child.pid,signal.SIGTERM)
   try:child.wait(timeout=5)
   except subprocess.TimeoutExpired:
    try:os.killpg(child.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    child.wait()
   rc=124
 try:os.killpg(child.pid,0);gone=False
 except ProcessLookupError:gone=True
 e["commands"].append({"label":label,"argv":list(map(str,args)),"cwd":str(cwd),"rc":rc,
 "seconds":time.monotonic()-start,"pid":child.pid,"pid_gone":not Path("/proc",str(child.pid)).exists(),"group_gone":gone});save()
 assert rc==0,(label,rc)
def compile_command(argv,original_source,new_source,new_obj,new_dep):
 a=argv[:]
 assert str(original_source) in a
 a=[str(new_source) if v==str(original_source) else v for v in a]
 pos=a.index("-o");a[pos+1]=str(new_obj)
 if "-MF" in a:a[a.index("-MF")+1]=str(new_dep)
 else:a+=["-MF",str(new_dep)]
 if "-MT" in a:a[a.index("-MT")+1]=str(new_obj)
 else:a+=["-MT",str(new_obj)]
 if "-MD" not in a:a+=["-MD"]
 a+=["-I"+str(cache)]
 assert "-O3" in a and "-DNDEBUG" in a and not any("-fsanitize" in v for v in a)
 return a
save()
try:
 stable()
 objects={};fresh=[]
 for name,cpp in [("authority","LobbyAuthority.cpp"),("coordinator","RoomCoordinator.cpp")]:
  row=next(r for r in prior["translation_units"] if Path(r["source"]).name==cpp)
  variant=cache/("LobbyAuthority.phase.cpp" if name=="authority" else "RoomCoordinator.phase.cpp")
  obj=out/(name+".o");dep=out/(name+".o.d")
  command=compile_command(shlex.split(row["command"]),row["source"],variant,obj,dep)
  if resume and obj.is_file() and dep.is_file():
   assert any(row["label"]=="compile-"+name and row["rc"]==0 for row in e["commands"])
   old_plan=json.loads((cache/"plan.before-cold-dump-fix.json").read_text())
   assert old_plan["artifacts"][variant.name]==sha(variant)
   assert old_plan["artifacts"]["PhaseTiming.hpp"]==sha(cache/"PhaseTiming.hpp")
   e["reused_successful_compilations"].append({"object":str(obj),"object_sha":sha(obj),"dep_sha":sha(dep),"variant_sha":sha(variant)})
  else:run("compile-"+name,command)
  objects[name]=str(obj);fresh.append({"original":row,"variant":str(variant),"variant_sha":sha(variant),"object":str(obj),"dependency":str(dep),"command":command})
 helper=cache/"native-co128-phase.cpp";obj=out/"helper.o";dep=out/"helper.o.d"
 command=compile_command(prior["helper_compile_command"],parent/"native-release66-manual2s.cpp",helper,obj,dep)
 run("compile-helper",command);fresh.append({"variant":str(helper),"variant_sha":sha(helper),"object":str(obj),"dependency":str(dep),"command":command})
 link=prior["helper_link_command"][:];link=[str(obj) if v==str(parent/"helper.o") else str(out/"helper") if v==str(parent/"helper") else v for v in link]
 cwd=Path(pmeta["link_derivation"]["cwd"]);replaced=[]
 for name,stem,member in [("authority","libarena_lobby_authority.a","LobbyAuthority.cpp.o"),("coordinator","libarena_lobby_room_coordinator.a","RoomCoordinator.cpp.o")]:
  hits=[i for i,v in enumerate(link) if Path(v).name==stem];assert len(hits)==1,hits
  i=hits[0];archive=(cwd/link[i]).resolve() if not Path(link[i]).is_absolute() else Path(link[i])
  members=subprocess.check_output(["ar","t",str(archive)],text=True).splitlines();assert members==[member],(archive,members)
  replaced.append({"archive":str(archive),"sha256":sha(archive),"sole_member":member,"replacement":objects[name]})
  link[i]=objects[name]
 assert not any("gtest" in v or "--wrap=" in v or "--whole-archive" in v or "--allow-multiple" in v for v in link)
 link+=["-Wl,-Map="+str(out/"helper.map")]
 run("link-helper",link,cwd)
 run("nm-helper",["nm","-C","--defined-only",str(out/"helper")])
 symbols=(out/"nm-helper.log").read_text()
 for marker in ("day35_authority_phase_variant_marker","day35_coordinator_phase_variant_marker"):assert marker in symbols,marker
 assert sum(line.endswith("arena::day35_phase::metrics") for line in symbols.splitlines())==1
 assert "testing::Test" not in symbols and "__wrap_fdatasync" not in symbols
 maptext=(out/"helper.map").read_text()
 assert "libarena_lobby_authority.a(" not in maptext and "libarena_lobby_room_coordinator.a(" not in maptext
 dependencies={}
 for row in fresh:
  row["object_sha"]=sha(row["object"]);row["dependency_sha"]=sha(row["dependency"])
  for token in shlex.split(Path(row["dependency"]).read_text().replace("\\\n"," ").split(":",1)[1]):
   f=Path(token);f=f if f.is_absolute() else root/f
   if f.is_file():dependencies[str(f.resolve())]=sha(f)
 run("ldd-helper",["ldd",str(out/"helper")])
 external={v:sha(v) for line in (out/"ldd-helper.log").read_text().splitlines() for v in line.split() if v.startswith("/") and Path(v).is_file()}
 assert not any("libubsan" in f or "libasan" in f or "libtsan" in f for f in external)
 stable()
 e.update(state="BUILT_AND_LINK_PROVED_NOT_RUN",fresh_translation_units=fresh,dependencies=dependencies,
   external=external,replaced_archives=replaced,link_command=link,link_cwd=str(cwd),
   variant_artifacts={str(f):sha(f) for f in [out/"helper",out/"helper.map"]+
     [Path(row[k]) for row in fresh for k in ("object","dependency")]},
   original_closure_unchanged=True,original_tu_count=len(prior["translation_units"]),
   actual_retained_original_tu_count=len(prior["translation_units"])-2,
   source_clean=True)
except Exception as exc:
 e.update(state="BUILD_SETUP_FAILURE_NOT_PRODUCT_RED",error=repr(exc))
 import traceback
 (out/"error.log").write_text(traceback.format_exc())
finally:
 save();print(json.dumps({"out":str(out),"state":e["state"],"error":e.get("error"),"profile_run":False}),flush=True)
 if e["state"]!="BUILT_AND_LINK_PROVED_NOT_RUN":raise SystemExit(1)

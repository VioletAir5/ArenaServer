#!/usr/bin/env python3
"""Authorized normal two-TU semantic check; requires explicit --run."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,re,shlex,shutil,subprocess,time,traceback,xml.etree.ElementTree as ET
a=argparse.ArgumentParser();a.add_argument("--run",action="store_true",required=True);a.parse_args()
C=Path(__file__).resolve().parent;P=json.loads((C/"plan.json").read_text())
R=Path(P["primary"]);W=Path(P["worktree"]);OLD=Path(P["origin_evidence"])
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert sha(__file__)==P["runner_sha"]
assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=R,text=True).strip()==P["base_commit"]
assert subprocess.check_output(["git","diff","--name-only"],cwd=R,text=True).splitlines()==sorted(P["source_sha"])
assert not subprocess.check_output(["git","diff","--cached","--name-only"],cwd=R,text=True).strip()
assert not any(os.environ.get(k) for k in ["LD_PRELOAD","LD_AUDIT"])
for n,h in P["source_sha"].items():assert sha(W/n)==h,n
assert (W/"tests/lobby/LobbyAuthorityTest.cpp").read_bytes().startswith(subprocess.check_output(["git","show",P["base_commit"]+":tests/lobby/LobbyAuthorityTest.cpp"],cwd=R))
origin=json.loads(OLD.read_text())
linkOrigin=next(x for x in origin["commands"] if x["label"]=="link-AH63")
baseline=next(x for x in linkOrigin["argv"] if x.endswith("/libarena_lobby_authority.a"))
assert baseline==P["baseline_archive"]
frozen=P["reuse_inputs"]
for name,h in frozen.items():assert sha(name)==h,name
O=C/("normal-"+datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S"));O.mkdir()
resource=lambda:{"fd":len(list(Path("/proc/self/fd").iterdir())),"threads":len(list(Path("/proc/self/task").iterdir()))}
E={"state":"PREPARING","source_sha_before":P["source_sha"],"reuse_inputs_before":frozen,"origin_evidence":str(OLD),"old_63_test_bytes_exact":True,"commands":[],"parent_before":resource()}
def save():(O/"evidence.json").write_text(json.dumps(E,indent=2)+"\n")
def call(label,args,cwd):
 t=time.monotonic()
 with (O/(label+".log")).open("w") as log:
  p=subprocess.Popen(args,cwd=cwd,stdout=log,stderr=subprocess.STDOUT)
  rec={"label":label,"argv":args,"cwd":str(cwd),"pid":p.pid};E["commands"].append(rec);save()
  rc=p.wait();rec.update(rc=rc,seconds=time.monotonic()-t,pid_gone=not Path("/proc",str(p.pid)).exists())
 save();print(label,rc,round(rec["seconds"],3),flush=True);return rc
def compileTU(name):
 rec=next(x for x in P["compile_commands"] if x["file"].endswith("/"+name))
 argv=shlex.split(rec["command"]);argv[argv.index("-o")+1]=str(O/(name+".o"))
 argv += ["-MD","-MF",str(O/(name+".o.d"))]
 assert "-g" in argv and "-fsanitize=undefined" in argv and "-std=gnu++23" in argv
 assert not any(v.startswith("-O") for v in argv)
 assert call("compile-"+name,argv,rec["directory"])==0
def link(name,archive):
 argv=linkOrigin["argv"][:]
 argv=[str(archive) if x.endswith("/libarena_lobby_authority.a") else x for x in argv]
 argv=[str(O/"LobbyAuthorityTest.cpp.o") if x.endswith("/LobbyAuthorityTest.cpp.o") else x for x in argv]
 argv[argv.index("-o")+1]=str(O/name)
 argv=[x for x in argv if not x.startswith("-Wl,-Map=")]+["-Wl,-Map="+str(O/(name+".map"))]
 assert call("link-"+name,argv,linkOrigin["cwd"])==0
 text=(O/(name+".map")).read_text()
 assert str(archive)+"(LobbyAuthority.cpp.o)" in text
 if str(archive)!=baseline:assert baseline+"(" not in text
def linkCo(archive):
 rec=next(x for x in origin["commands"] if x["label"]=="link-Co33")
 argv=[str(archive) if x.endswith("/libarena_lobby_authority.a") else x for x in rec["argv"]]
 argv[argv.index("-o")+1]=str(O/"Co33")
 argv=[x for x in argv if not x.startswith("-Wl,-Map=")]+["-Wl,-Map="+str(O/"Co33.map")]
 assert call("link-Co33",argv,rec["cwd"])==0
 text=(O/"Co33.map").read_text();assert str(archive)+"(LobbyAuthority.cpp.o)" in text
 assert baseline+"(" not in text
 defunct=[x for x in rec["argv"] if x.endswith("/libarena_lobby_authority.a") and x!=str(archive)]
 assert all(x+"(" not in text for x in defunct)
def run(name,filters,expected):
 args=[str(O/name),"--gtest_output=xml:"+str(O/(name+".xml"))]
 if filters:args+=["--gtest_filter="+":".join(filters)]
 rc=call("run-"+name,args,O);cases=[]
 for c in ET.parse(O/(name+".xml")).iter("testcase"):
  cases.append({"name":c.attrib["classname"]+"."+c.attrib["name"],"failures":[f.attrib.get("message") for f in c.findall("failure")],"skipped":len(c.findall("skipped"))})
 E[name]={"rc":rc,"cases":cases,"count":len(cases),"failed":[c for c in cases if c["failures"]]};save()
 if rc:print((O/("run-"+name+".log")).read_text()[-12000:],flush=True)
 assert rc==0 and len(cases)==expected and not any(c["skipped"] for c in cases),name
print("OUTPUT",O,flush=True);save();os.environ["UBSAN_OPTIONS"]="halt_on_error=1:print_stacktrace=1"
try:
 compileTU("LobbyAuthorityTest.cpp")
 E["same_Test_o_sha"]=sha(O/"LobbyAuthorityTest.cpp.o")
 link("baseline-new2",Path(baseline));run("baseline-new2",P["new_tests"],2)
 compileTU("LobbyAuthority.cpp")
 private=O/"libarena_lobby_authority.a";shutil.copyfile(baseline,private)
 members=subprocess.check_output(["ar","t",baseline],text=True).splitlines()
 assert members.count("LobbyAuthority.cpp.o")==1
 untouched={m:subprocess.check_output(["ar","p",baseline,m]) for m in members if m!="LobbyAuthority.cpp.o"}
 assert call("replace-Authority",["ar","r",str(private),str(O/"LobbyAuthority.cpp.o")],R)==0
 assert call("index-Authority",["ranlib",str(private)],R)==0
 assert subprocess.check_output(["ar","t",str(private)],text=True).splitlines()==members
 assert all(subprocess.check_output(["ar","p",str(private),m])==v for m,v in untouched.items())
 assert subprocess.check_output(["ar","p",str(private),"LobbyAuthority.cpp.o"])==(O/"LobbyAuthority.cpp.o").read_bytes()
 E["other_archive_members_unchanged"]=True;E["archive_members"]=members
 link("candidate-all65",private)
 inventory=subprocess.check_output([str(O/"candidate-all65"),"--gtest_list_tests"],text=True);(O/"inventory.txt").write_text(inventory)
 names=[];suite=""
 for line in inventory.splitlines():
  if line and not line.startswith(" ") and line.endswith("."):suite=line.strip()
  elif line.startswith("  "):names.append(suite+line.strip().split(" #")[0])
 E["inventory"]=names;E["inventory_count"]=len(names);save();assert len(names)==65
 run("candidate-all65",[],65)
 linkCo(private);run("Co33",[],33)
 E["state"]="BASELINE_NEW2_AND_CANDIDATE_AH65_CO33_PASS"
except Exception as ex:
 E.update(state="FAILURE_PRESERVED",error=repr(ex));(O/"error.log").write_text(traceback.format_exc())
finally:
 E["source_sha_after"]={n:sha(W/n) for n in P["source_sha"]};E["reuse_inputs_after"]={n:sha(n) for n in frozen}
 E["sources_unchanged"]=E["source_sha_after"]==P["source_sha"];E["reuse_inputs_unchanged"]=E["reuse_inputs_after"]==frozen
 E["parent_after"]=resource();E["all_child_pids_gone"]=all(x["pid_gone"] for x in E["commands"])
 if (O/"LobbyAuthorityTest.cpp.o").exists():E["same_Test_o_sha_after"]=sha(O/"LobbyAuthorityTest.cpp.o")
 if E["state"]=="BASELINE_NEW2_AND_CANDIDATE_AH65_CO33_PASS" and not (E["sources_unchanged"] and E["reuse_inputs_unchanged"] and E["parent_before"]==E["parent_after"] and E["all_child_pids_gone"]):E.update(state="FAILURE_PRESERVED",error="stability/resource invariant failed")
 save()
print(json.dumps({"state":E["state"],"out":str(O),"error":E.get("error")}),flush=True)
raise SystemExit(0 if E["state"]=="BASELINE_NEW2_AND_CANDIDATE_AH65_CO33_PASS" else 1)

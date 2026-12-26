from pathlib import Path
import os,sys,json,subprocess,time,hashlib,signal,re,shlex,datetime
import xml.etree.ElementTree as ET
root=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness")
build=root/"build";base=root/".cache/day35-observability/ack-implementation"
phase="cross-221"
is_red=False
expected_counts={
 "arena_lobby_authority_tests":57,
 "arena_lobby_replay_tests":14,
 "arena_room_migration_tests":33,
 "arena_lobby_replay_store_tests":19,
 "arena_room_archive_migration_tests":22,
 "arena_lobby_archive_view_tests":23,
 "arena_lobby_service_tests":31,
 "arena_lobby_room_coordinator_tests":22,
}
bins={str(build/"tests/lobby"/name):count for name,count in expected_counts.items()}
out=base/(phase+"-"+datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S"))
out.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
owned=["services/lobby/include/lobby/LobbyAuthority.h","services/lobby/src/LobbyAuthority.cpp",
"services/lobby/include/lobby/AckLatencyHistogram.h","tests/lobby/LobbyAuthorityTest.cpp"]
tracked=subprocess.check_output(["git","ls-files","-z"],cwd=root).decode().split("\0")
sources=sorted(set(owned+[n for n in tracked if n and
 (Path(n).suffix in (".h",".hpp",".c",".cpp",".proto",".py") or Path(n).name=="CMakeLists.txt")]))
source_before={n:sha(root/n) for n in sources}
env=os.environ.copy();env["UBSAN_OPTIONS"]="halt_on_error=1:print_stacktrace=1"
e={"phase":phase,"out":str(out),"head":subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip(),
"scope":"normal Debug gcc15 UBSan Authority component, not load/P99/SAN-wide acceptance",
"source_before":source_before,"owned_before":{n:source_before[n] for n in owned},
"commands":[],"forced":False,"accepted":False,
"runner_pid":os.getpid(),"fds_before":len(list(Path("/proc/self/fd").iterdir())),
"threads_before":len(list(Path("/proc/self/task").iterdir()))}
def save():(out/"evidence.json").write_text(json.dumps(e,indent=2)+"\n")
def gone(group):
 try:os.killpg(group,0);return False
 except ProcessLookupError:return True
 except PermissionError:return False
def run(label,args,timeout,allow_failure=False):
 start=time.monotonic()
 with (out/(label+".log")).open("w") as log:
  p=subprocess.Popen(args,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  e["live"]={"label":label,"pid":p.pid};save()
  print(json.dumps({"label":label,"pid":p.pid,"out":str(out)}),flush=True)
  try:rc=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   e["forced"]=True
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=10)
   except subprocess.TimeoutExpired:
    try:os.killpg(p.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    p.wait()
   rc=124
 item={"label":label,"argv":args,"rc":rc,"elapsed":time.monotonic()-start,
 "pid":p.pid,"pid_gone":not Path("/proc/"+str(p.pid)).exists(),"process_group_gone":gone(p.pid)}
 e["commands"].append(item);e.pop("live",None);save()
 if rc and not allow_failure:raise RuntimeError(label+" failed:"+str(rc))
 return rc
def compiled_mapping():
 rows=[]
 for line in (out/"build.log").read_text().splitlines():
  try:a=shlex.split(line)
  except ValueError:continue
  if "-c" not in a or "-o" not in a:continue
  cwd=Path(a[1]) if len(a)>2 and a[0]=="cd" else build
  resolve=lambda p:(cwd/p).resolve() if not Path(p).is_absolute() else Path(p)
  src=resolve(a[a.index("-c")+1]);obj=resolve(a[a.index("-o")+1])
  if not src.is_file() or not obj.is_file():continue
  dep=resolve(a[a.index("-MF")+1]) if "-MF" in a else Path(str(obj)+".d")
  rows.append({"source":str(src),"source_sha256":sha(src),"object":str(obj),"object_sha256":sha(obj),
   "dep":str(dep),"argv":a,"dep_sha256":sha(dep) if dep.is_file() else None})
 return rows
def artifacts(mapping):
 files={};inputs={}
 for row in mapping:
  for name in ("object","dep"):
   p=Path(row[name])
   if p.is_file():files[str(p)]=sha(p)
  p=Path(row["dep"])
  if p.is_file():
   body=p.read_text().replace("\\\n"," ").split(":",1)[1]
   for name in shlex.split(body):
    q=Path(name)
    if not q.is_absolute():q=build/q
    if q.is_file():inputs[str(q.resolve())]=sha(q)
 binaries=[Path(path) for path in bins]+[build/"services/lobby/arena_replay_export"]
 for binary in binaries:
  link=binary.parent/("CMakeFiles/"+binary.name+".dir/link.txt")
  files[str(binary)]=sha(binary);files[str(link)]=sha(link)
  for item in shlex.split(link.read_text()):
   if item.endswith(".a") or ".so" in item:
    p=Path(item) if Path(item).is_absolute() else binary.parent/item
    if p.is_file():files[str(p.resolve())]=sha(p)
  ldd=subprocess.run(["ldd",str(binary)],text=True,capture_output=True,check=True)
  (out/("ldd-"+binary.name+".log")).write_text(ldd.stdout+ldd.stderr)
  for name in re.findall(r"(/[^\s()]+)",ldd.stdout):
   p=Path(name)
   if p.is_file():files[str(p.resolve())]=sha(p)
 return {"artifacts":files,"actual_dep_inputs":inputs}
save()
try:
 assert (root/"build/CMakeCache.txt").is_file()
 assert Path("/home/wzt/ArenaServer/build/_deps/googletest-src/CMakeLists.txt").is_file()
 e["cmake_cache_sha256"]=sha(build/"CMakeCache.txt")
 args=["cmake","--build",str(build)]
 if phase=="red":args+=["--clean-first"]
 args+=["--parallel","2","--target"]+list(expected_counts)+["--verbose"]
 run("build",args,1800)
 mapping=compiled_mapping();e["actual_compilations"]=mapping
 if phase=="red":
  assert any(r["source"]==str(root/owned[1]) for r in mapping),"Authority.cpp not actually recompiled"
  assert any(r["source"]==str(root/owned[3]) for r in mapping),"AuthorityTest.cpp not actually recompiled"
 else:
  prior=json.loads(Path(sys.argv[1]).read_text());inherited=prior.get("full_compilation_mapping",prior["actual_compilations"])
  byobject={r["object"]:r for r in inherited};byobject.update({r["object"]:r for r in mapping})
  mapping=list(byobject.values());e["inherited_green57_evidence"]=sys.argv[1]
  e["full_compilation_mapping"]=mapping
 a=artifacts(mapping);e["before_tests"]=a;save()
 assert str(root/owned[2]) in a["actual_dep_inputs"],"new Histogram header missing from actual dependency closure"
 inventory=subprocess.run(["ctest","--test-dir",str(build),"--show-only=json-v1"],
   cwd=root,text=True,capture_output=True,check=True)
 (out/"inventory.json").write_text(inventory.stdout);(out/"inventory.stderr").write_text(inventory.stderr)
 tests=json.loads(inventory.stdout)["tests"]
 selected_rows=[t for t in tests if t.get("command") and t["command"][0] in bins]
 from collections import Counter
 actual_counts=Counter(t["command"][0] for t in selected_rows)
 assert actual_counts==bins,(actual_counts,bins)
 registered=[t["name"] for t in selected_rows]
 assert len(registered)==221 and len(set(registered))==221
 selected=registered
 e["expected_counts"]=bins;e["registered_count"]=len(registered);e["selected"]=selected;save()
 pattern="^("+"|".join(re.escape(n) for n in selected)+")$"
 rc=run("ctest",["ctest","--test-dir",str(build),"--parallel","1","--timeout","30",
 "--output-on-failure","--no-tests=error","--output-junit",str(out/"junit.xml"),"-R",pattern],300,True)
 cases=ET.parse(out/"junit.xml").getroot().findall(".//testcase")
 assert len(cases)==len(selected) and {x.attrib["name"] for x in cases}==set(selected)
 failed=[x.attrib["name"] for x in cases if x.find("failure") is not None or x.find("error") is not None]
 skipped=[x.attrib["name"] for x in cases if x.find("skipped") is not None]
 e["junit"]={"total":len(cases),"failed":failed,"skipped":skipped,"passed":len(cases)-len(failed)-len(skipped)}
 e["after_tests"]=artifacts(mapping);e["artifacts_stable"]=e["before_tests"]==e["after_tests"]
 e["source_after"]={n:sha(root/n) for n in sources};e["sources_stable"]=source_before==e["source_after"]
 assert e["artifacts_stable"] and e["sources_stable"] and not skipped
 assert not e["forced"] and all(c["pid_gone"] and c["process_group_gone"] for c in e["commands"])
 if is_red:
  assert set(failed)==set(prepared["expectedRuntimeRed"]),(failed,prepared["expectedRuntimeRed"])
  assert rc!=0
  byname={x.attrib["name"]:"".join(x.itertext()) for x in cases}
  multi=byname["LobbyAuthorityTest.AutoAckObserverCountsEveryRoomOnlyAfterTheSharedWalAck"]
  throwing=byname["LobbyAuthorityTest.ThrowingAutoAckObserverDoesNotUndoTheBusinessAck"]
  assert "capture->count" in multi and "Which is: 0" in multi,"multiroom did not reach missing observer assertion"
  assert "autoAckObservationFailures" in throwing and "Which is: 0" in throwing,"throwing observer has unexpected failure"
  assert not any(word in multi+throwing for word in ["***Timeout","Segmentation fault","runtime error:"]), "non-assertion failure"
  e["redFailureClassification"]="Both real cases reached missing observer behavior assertions; setup and one-WAL checks passed."
  e["accepted"]=True;e["state"]="EXPECTED_RUNTIME_RED_PRESERVED"
 else:
  assert rc==0 and not failed
  e["accepted"]=True;e["state"]="GREEN_221"
except Exception as exc:
 e["state"]="FAILED_NOT_ACCEPTED";e["error"]=repr(exc)
 import traceback
 (out/"runner-error.log").write_text(traceback.format_exc())
finally:
 e["fds_after"]=len(list(Path("/proc/self/fd").iterdir()))
 e["threads_after"]=len(list(Path("/proc/self/task").iterdir()))
 save();print(json.dumps({"out":str(out),"state":e.get("state"),"accepted":e["accepted"],
 "junit":e.get("junit"),"error":e.get("error")}),flush=True)
 if not e["accepted"]:sys.exit(1)

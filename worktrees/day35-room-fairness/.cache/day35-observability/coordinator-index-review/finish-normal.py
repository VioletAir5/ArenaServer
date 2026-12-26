from pathlib import Path
import subprocess,json,hashlib,time,os,signal,re,shlex,sys
import xml.etree.ElementTree as ET
root=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness")
build=root/"build";out=Path(sys.argv[1])
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
e=json.loads((out/"evidence.json").read_text())
assert e["state"]=="BUILT"
def save():(out/"evidence.json").write_text(json.dumps(e,indent=2)+"\n")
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
 binary=build/"tests/lobby/arena_lobby_room_coordinator_tests"
 link=binary.parent/"CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt"
 files[str(binary)]=sha(binary);files[str(link)]=sha(link)
 for item in shlex.split(link.read_text()):
  if item.endswith(".a") or ".so" in item:
   p=Path(item) if Path(item).is_absolute() else binary.parent/item
   if p.is_file():files[str(p.resolve())]=sha(p)
 ldd=subprocess.run(["ldd",str(binary)],text=True,capture_output=True,check=True)
 (out/"ldd.log").write_text(ldd.stdout+ldd.stderr)
 for name in re.findall(r"(/[^\s()]+)",ldd.stdout):
  p=Path(name)
  if p.is_file():files[str(p.resolve())]=sha(p)
 return {"artifacts":files,"actual_dep_inputs":inputs}

try:
 mapping=compiled_mapping();e["actual_compilations"]=mapping
 for src in ("services/lobby/src/RoomCoordinator.cpp","tests/lobby/RoomCoordinatorTest.cpp"):
  assert any(row["source"]==str(root/src) for row in mapping),("missing actual-c",src)
 e["before_tests"]=artifacts(mapping)
 header=str(root/"services/lobby/src/RoomJobIndex.h")
 assert header in e["before_tests"]["actual_dep_inputs"]
 old=subprocess.check_output(["git","show","HEAD:tests/lobby/RoomCoordinatorTest.cpp"],cwd=root,text=True)
 pattern=r"\bTEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)"
 old_names=[a+"."+b for a,b in re.findall(pattern,old)];assert len(old_names)==22
 current=(root/"tests/lobby/RoomCoordinatorTest.cpp").read_text()
 first_old=old.index("TEST(RoomCoordinator,")
 current_old=current.index("TEST(RoomCoordinator,")
 e["old22_test_bodies_unchanged"]=old[first_old:].rstrip()==current[current_old:].rstrip()
 assert e["old22_test_bodies_unchanged"]
 inv=subprocess.run(["ctest","--test-dir",str(build),"--show-only=json-v1"],cwd=root,text=True,capture_output=True,check=True)
 (out/"inventory.json").write_text(inv.stdout);(out/"inventory.stderr").write_text(inv.stderr)
 binary=str(build/"tests/lobby/arena_lobby_room_coordinator_tests")
 names=[t["name"] for t in json.loads(inv.stdout)["tests"] if t.get("command") and t["command"][0]==binary]
 assert len(names)==24 and len(set(names))==24 and set(old_names)<=set(names)
 e["selected"]=names;e["old22"]=old_names;e["state"]="CTEST_STARTED";save()
 args=["ctest","--test-dir",str(build),"--parallel","1","--timeout","30","--output-on-failure",
 "--no-tests=error","--output-junit",str(out/"junit.xml"),"-R","^("+"|".join(re.escape(n) for n in names)+")$"]
 env=os.environ.copy();env["UBSAN_OPTIONS"]="halt_on_error=1:print_stacktrace=1"
 start=time.monotonic()
 with (out/"ctest.log").open("w") as log:
  p=subprocess.Popen(args,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  e["ctest_pid"]=p.pid;e["ctest_argv"]=args;save()
  print(json.dumps({"stage":"CTEST_LIVE","pid":p.pid,"out":str(out)}),flush=True)
  try:rc=p.wait(timeout=180)
  except subprocess.TimeoutExpired:
   e["forced"]=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:
    try:os.killpg(p.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    p.wait()
   rc=124
 e["ctest_rc"]=rc;e["ctest_seconds"]=time.monotonic()-start;e["ctest_pid_gone"]=not Path("/proc",str(p.pid)).exists()
 try:os.killpg(p.pid,0);e["ctest_group_gone"]=False
 except ProcessLookupError:e["ctest_group_gone"]=True
 cases=ET.parse(out/"junit.xml").getroot().findall(".//testcase")
 assert len(cases)==24 and {t.attrib["name"] for t in cases}==set(names)
 bad=[t.attrib["name"] for t in cases if t.find("failure") is not None or t.find("error") is not None]
 skipped=[t.attrib["name"] for t in cases if t.find("skipped") is not None]
 e["junit"]={"total":len(cases),"failed":bad,"skipped":skipped,"passed":len(cases)-len(bad)-len(skipped)}
 e["after_tests"]=artifacts(mapping);e["artifacts_stable"]=e["before_tests"]==e["after_tests"]
 e["owned_after_tests"]={n:sha(root/n) for n in e["owned_before"]}
 e["owned_stable"]=e["owned_before"]==e["owned_after_tests"]
 assert rc==0 and not bad and not skipped and e["artifacts_stable"] and e["owned_stable"] and not e["forced"]
 assert e["ctest_pid_gone"] and e["ctest_group_gone"]
 e["state"]="COORDINATOR24_GREEN"
except Exception as exc:
 e["state"]="FAILED_NO_RETRY";e["error"]=repr(exc)
 import traceback
 (out/"postbuild-error.log").write_text(traceback.format_exc())
finally:
 save();print(json.dumps({"out":str(out),"state":e["state"],"junit":e.get("junit"),"error":e.get("error")}),flush=True)
 if e["state"]!="COORDINATOR24_GREEN":raise SystemExit(1)

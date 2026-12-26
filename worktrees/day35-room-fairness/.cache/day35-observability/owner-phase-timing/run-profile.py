from pathlib import Path
import json,subprocess,hashlib,time,datetime,os,signal,resource,threading,csv,sys
root=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness")
cache=Path(__file__).resolve().parent
build=Path(sys.argv[1]).resolve()
assert build.is_relative_to(cache)
built=json.loads((build/"evidence.json").read_text())
assert built["state"]=="BUILT_AND_LINK_PROVED_NOT_RUN" and not built["profile_run"]
parent=root/".cache/release66-diagnostic/release66-20261106-005457"
prior=json.loads((parent/"build-audit.json").read_text())
plan=json.loads((cache/"plan.json").read_text())
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
out=cache/("profile-"+datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S"));out.mkdir()
state=out/"measurement";state.mkdir()
e={"state":"STARTED_ONE_UNSCORED_PROFILE","build":str(build),"out":str(out),"runner_sha":sha(__file__),
   "profile_build_sha":sha(build/"evidence.json"),"formal_slo":False,"p99_ms":None,"forced":False,
   "parameter_parity":"original Co128 manual2s helper unchanged; no automatic cohort/hotload acceptance",
   "source_commit":subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip()}
def save():(out/"evidence.json").write_text(json.dumps(e,indent=2)+"\n")
def stable():
 assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip()=="66a26858dd4a14df23fe5bf37a4d9c17e14be28a"
 assert not subprocess.check_output(["git","status","--porcelain"],cwd=root,text=True)
 assert built["plan_sha"]==sha(cache/"plan.json")
 for name,value in plan["artifacts"].items():assert sha(cache/name)==value,name
 for group in ("variant_artifacts","dependencies","external"):
  assert all(sha(p)==v for p,v in built[group].items()),group
 for group in ("libraries","dependencies","external","binaries"):
  assert all(sha(p)==v for p,v in prior[group].items()),group
 for row in prior["translation_units"]:
  assert sha(row["source"])==row["source_sha"] and sha(row["object"])==row["object_sha"] and sha(row["dependency_file"])==row["dependency_sha"],row["source"]
def no_core():resource.setrlimit(resource.RLIMIT_CORE,(0,0))
class Clocks:
 def __init__(self):self.done=threading.Event();self.rows=[]
 def start(self):
  def loop():
   with (out/'raw-clocks.csv').open('w',newline='') as f:
    w=csv.writer(f);w.writerow(['realtime_ns','monotonic_ns','monotonic_raw_ns','rt_minus_mono_ns','mono_minus_raw_ns'])
    while not self.done.is_set():
     r=time.clock_gettime_ns(time.CLOCK_REALTIME);m=time.clock_gettime_ns(time.CLOCK_MONOTONIC);raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW);row=[r,m,raw,r-m,m-raw];self.rows.append(row);w.writerow(row);f.flush();self.done.wait(.01)
  self.thread=threading.Thread(target=loop);self.thread.start()
 def finish(self):
  self.done.set();self.thread.join();return {'samples':len(self.rows),'max_rt_mono_step_ns':max((abs(b[3]-a[3]) for a,b in zip(self.rows,self.rows[1:])),default=0),'max_mono_raw_step_ns':max((abs(b[4]-a[4]) for a,b in zip(self.rows,self.rows[1:])),default=0)}

save()
try:
 stable();clock=Clocks();clock.start();start=time.monotonic()
 try:
  with (out/"run.log").open("w") as log:
   child=subprocess.Popen([str(build/"helper"),str(state)],cwd=root,stdout=log,stderr=subprocess.STDOUT,
      start_new_session=True,preexec_fn=no_core)
   e["pid"]=child.pid;save();print(json.dumps({"pid":child.pid,"out":str(out),"stage":"ONE_UNSCORED_PROFILE_LIVE"}),flush=True)
   try:rc=child.wait(timeout=600)
   except subprocess.TimeoutExpired:
    e["forced"]=True;os.killpg(child.pid,signal.SIGTERM)
    try:child.wait(timeout=5)
    except subprocess.TimeoutExpired:
     try:os.killpg(child.pid,signal.SIGKILL)
     except ProcessLookupError:pass
     child.wait()
    rc=124
 finally:e["raw_clocks"]=clock.finish()
 e["native_exit"]=rc;e["elapsed_seconds"]=time.monotonic()-start
 e["pid_gone"]=not Path("/proc",str(child.pid)).exists()
 try:os.killpg(child.pid,0);e["group_gone"]=False
 except ProcessLookupError:e["group_gone"]=True
 text=(out/"run.log").read_text();lines=[l for l in text.splitlines() if l.startswith(
 ("RESULT ","PHYSICAL_BARRIER ","ARCHIVE_CLOSED ","MEASUREMENT ","ACTUAL_STATE ","PHASE_DUMP ","DIAGNOSTIC_ERROR ","CLOSE_FAILURE "))]
 e["summary_lines"]=lines
 def fields(prefix):
  found=[l for l in lines if l.startswith(prefix)]
  assert len(found)==1,(prefix,found)
  return {k:(int(v) if v.isdigit() else v) for k,v in (x.split("=",1) for x in found[0].split()[1:] if "=" in x)}
 result=fields("RESULT ");measurement=fields("MEASUREMENT ");physical=fields("PHYSICAL_BARRIER ");dump=fields("PHASE_DUMP ")
 e["result"]=result;e["measurement"]=measurement
 assert rc in (0,2),("helper exit",rc)
 assert result["ran"]==1 and result["closed"]==1 and physical["proven"]==1
 assert result["fd_before"]==result["fd_after"] and result["threads_before"]==result["threads_after"]
 assert not e["forced"] and e["pid_gone"] and e["group_gone"]
 assert dump["ok"]==1
 profile=json.loads((state/"phase-timing.json").read_text())
 assert profile["authority_marker"]==0xd350a11000000001
 assert profile["coordinator_marker"]==0xd350c00000000001
 snapshots=profile["snapshots"]
 assert len(snapshots)==3 and [s["name"] for s in snapshots]==["pre_measure","post_measure_return","physical_closed"]
 for s in snapshots:
  assert s["filled"] and not s["overflow"]
  assert len(s["phases"])==10
  for phase in s["phases"]:
   assert phase["clockFailures"]==0
   if "sampled_1_in_64" not in phase["name"]:assert phase["calls"]==phase["timedSamples"],phase
 for left,right in zip(snapshots,snapshots[1:]):
  assert right["mono_ns"]>=left["mono_ns"]
  for a,b in zip(left["phases"],right["phases"]):
   for key in ("calls","timedSamples","wall_ns","thread_cpu_ns"):
    assert b[key]>=a[key],(a,b,key)
  for key,value in left["reasons"].items():
   if key!="eligible.running_size_max":assert right["reasons"][key]>=value
 table=[]
 pre,post,closed=snapshots
 for a,b in zip(pre["phases"],post["phases"]):
  row={"phase":b["name"]}
  for key in ("calls","timedSamples","wall_ns","thread_cpu_ns"):row[key]=b[key]-a[key]
  row["max_wall_ns_cumulative_through_post"]=b["max_wall_ns"]
  row["max_thread_cpu_ns_cumulative_through_post"]=b["max_thread_cpu_ns"]
  row["timing_scope"]="sampled1of64-only-no-total-extrapolation" if "sampled_1_in_64" in b["name"] else "exact all synchronous calls; inclusive"
  table.append(row)
 e["measurement_phase_deltas"]=table
 e["measurement_reason_deltas"]={k:post["reasons"][k]-v for k,v in pre["reasons"].items() if k!="eligible.running_size_max"}
 e["eligible_running_size_max_cumulative_through_post"]=post["reasons"]["eligible.running_size_max"]
 e["driver_capture_mono_ns"]=profile["original_driver_capture_mono_ns"]
 e["post_snapshot_minus_driver_capture_ns"]=post["mono_ns"]-profile["original_driver_capture_mono_ns"]
 e["pre_snapshot_mono_ns"]=pre["mono_ns"];e["post_snapshot_mono_ns"]=post["mono_ns"]
 assert profile["original_driver_capture_mono_ns"]>0
 assert sum(p["calls"] for p in closed["phases"][:2])>0
 assert closed["phases"][6]["calls"]>0
 stable();e["source_and_original_closure_stable"]=True
 e["phase_dump_sha256"]=sha(state/"phase-timing.json")
 e["state"]="PROFILE_EVIDENCE_VALID_NOT_SLO"
 (out/"measurement-phase-table.json").write_text(json.dumps(table,indent=2)+"\n")
except Exception as exc:
 e["state"]="PROFILE_INVALID_NO_RETRY";e["error"]=repr(exc)
 import traceback
 (out/"error.log").write_text(traceback.format_exc())
finally:
 save();print(json.dumps({"out":str(out),"state":e["state"],"native_exit":e.get("native_exit"),
 "result":e.get("result"),"error":e.get("error")}),flush=True)
 if e["state"]!="PROFILE_EVIDENCE_VALID_NOT_SLO":raise SystemExit(1)

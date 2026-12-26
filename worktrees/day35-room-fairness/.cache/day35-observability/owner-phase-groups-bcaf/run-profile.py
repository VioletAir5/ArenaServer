from pathlib import Path
import json,subprocess,hashlib,time,datetime,os,signal,resource,threading,csv,sys
root=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness")
cache=Path(__file__).resolve().parent
build=Path(sys.argv[1]).resolve()
assert build.is_relative_to(cache)
built=json.loads((build/"evidence.json").read_text())
assert built["state"]=="BUILT_AND_LINK_PROVED_NOT_RUN" and not built["profile_run"]
parent=root/".cache/co-optimized-release/optimized-bcaf78e"
pmeta=json.loads((parent/"evidence.json").read_text())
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
 assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip()==plan["sourceHead"]
 assert not subprocess.check_output(["git","status","--porcelain"],cwd=root,text=True)
 assert built["plan_sha"]==sha(cache/"plan.json")
 for name,value in plan["files"].items():assert sha(cache/name)==value,name
 for group in ("variant_artifacts","dependencies","external"):
  assert all(sha(p)==v for p,v in built[group].items()),group
 for path,value in pmeta["source_hashes"].items():assert sha(root/path)==value,path
 for path,value in plan["sourceSHA256"].items():assert sha(root/path)==value,path
 for path,value in pmeta["artifacts"].items():assert sha(path)==value,path
 assert built["source_archive_verified_files"]==len(pmeta["source_hashes"])
 assert built["current_privateheader_actual_d_proved"]
 assert built["header_scope_hotpath_unchanged"]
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
 stable()
 with (cache/'profile-once.claim').open('x') as claim:claim.write(str(out)+'\n')
 clock=Clocks();clock.start();start=time.monotonic()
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
 assert profile["coordinator_marker"]==0xd350c00000000004
 assert profile['worker_group_marker']==0xd350d00000000001
 assert profile['archiver_group_marker']==0xd350a2c000000001
 assert profile['store_group_marker']==0xd350a2d000000001
 depth=json.loads((state/'owner-depth.json').read_text())
 assert depth['filled']==[True,True,True]
 assert len(depth['depth'])==3 and all(len(row)==5 and all(v==0 for v in row) for row in depth['depth'])
 assert 'OWNER_DEPTH_DUMP ok=1' in text
 e['cold_owner_depth']=depth
 snapshots=profile["snapshots"]
 assert len(snapshots)==3 and [s["name"] for s in snapshots]==["pre_measure","post_measure_return","physical_closed"]
 for s in snapshots:
  assert s["filled"] and not s["overflow"]
  assert isinstance(s["owner_thread_cpu_ns"],int) and s["owner_thread_cpu_ns"]>=0
  assert len(s["phases"])==10
  for phase in s["phases"]:
   assert phase["clockFailures"]==0
   if "sampled_1_in_64" not in phase["name"]:assert phase["calls"]==phase["timedSamples"],phase
 for left,right in zip(snapshots,snapshots[1:]):
  assert right["mono_ns"]>=left["mono_ns"]
  assert right["owner_thread_cpu_ns"]>=left["owner_thread_cpu_ns"]
  for a,b in zip(left["phases"],right["phases"]):
   for key in ("calls","timedSamples","wall_ns","thread_cpu_ns"):
    assert b[key]>=a[key],(a,b,key)
  for key,value in left["reasons"].items():
   if key!="eligible.running_size_max":assert right["reasons"][key]>=value
 table=[]
 pre,post,closed=snapshots
 owner_cpu=post["owner_thread_cpu_ns"]-pre["owner_thread_cpu_ns"]
 owner_wall=post["mono_ns"]-pre["mono_ns"]
 assert owner_cpu>0 and owner_wall>0
 e["measurement_owner_thread_cpu_ns"]=owner_cpu
 e["measurement_snapshot_wall_ns"]=owner_wall
 e["owner_total_scope"]="Cold S1-S0 main/owner THREAD_CPUTIME; excludes Worker compute-thread CPU. This is post-measure-return window, not original driver snapshot. Inclusive parent/child CPU is never additive."
 e["cold_owner_thread_cpu_snapshots"]=[s["owner_thread_cpu_ns"] for s in snapshots]
 for a,b in zip(pre["phases"],post["phases"]):
  row={"phase":b["name"]}
  for key in ("calls","timedSamples","wall_ns","thread_cpu_ns"):row[key]=b[key]-a[key]
  row["max_wall_ns_cumulative_through_post"]=b["max_wall_ns"]
  row["max_thread_cpu_ns_cumulative_through_post"]=b["max_thread_cpu_ns"]
  row["timing_scope"]="sampled1of64-only-no-total-extrapolation" if "sampled_1_in_64" in b["name"] else "exact all synchronous calls; inclusive"
  table.append(row)
 e["measurement_phase_deltas"]=table
 groupNames=['coordinator.proposal','worker.owner','archiver.owner','archive_store.owner_delivery','harness.sample']
 for snap in snapshots:
  groups=snap['owner_groups'];assert len(groups)==5 and [g['name'] for g in groups]==groupNames
  for g in groups:
   assert all(isinstance(g[k],int) and g[k]>=0 for k in ['entries','outer_root_calls','wall_ns','thread_cpu_ns','max_wall_ns','max_thread_cpu_ns','clockFailures'])
   assert g['entries']>=g['outer_root_calls'] and g['clockFailures']==0
 for left,right in zip(snapshots,snapshots[1:]):
  for a,b in zip(left['owner_groups'],right['owner_groups']):
   for key in ['entries','outer_root_calls','wall_ns','thread_cpu_ns']:assert b[key]>=a[key],(a,b,key)
 groupTable=[]
 for a,b in zip(pre['owner_groups'],post['owner_groups']):
  row={'name':b['name'],**{key:b[key]-a[key] for key in ['entries','outer_root_calls','wall_ns','thread_cpu_ns']},
   'max_wall_ns_cumulative_through_post':b['max_wall_ns'],'max_thread_cpu_ns_cumulative_through_post':b['max_thread_cpu_ns']}
  row['individual_owner_cpu_share_percent']=100*row['thread_cpu_ns']/owner_cpu
  groupTable.append(row)
 e['measurement_owner_group_deltas']=groupTable
 e['cold_owner_groups']=[snap['owner_groups'] for snap in snapshots]
 e['owner_groups_scope']='Only same-thread same-group outer root calls timed. Crossgroup and original10phase parents remain inclusive, not additive. No phase spans async wait or worker compute thread. Function parameter/handler capture destructors and other unmapped owner work remain residual; not complete owner attribution.'
 (out/'measurement-owner-groups.json').write_text(json.dumps(groupTable,indent=2)+'\n')
 # Every stage remains an independent observation, never a unique-failure sum.
 stages=['synchronous_admission','accepted_rpc_owner_completion','action_complete_true','action_complete_false']
 statuses=['OK','INVALID_ARGUMENT','NOT_FOUND','UNAVAILABLE','OVERLOADED','DEADLINE_EXCEEDED','CANCELLED','CONFLICT','INTERNAL','OUTCOME_UNKNOWN','UNAUTHENTICATED','INCOMPATIBLE_VERSION','CALL_CYCLE','OTHER']
 for snap in snapshots:
  assert set(snap['data_boundaries'])==set(stages)
  assert isinstance(snap['coordinator_rejected'],int) and snap['coordinator_rejected']>=0
  assert isinstance(snap['data_done_false'],int) and 0<=snap['data_done_false']<=snap['coordinator_rejected']
  for stage in stages:
   assert set(snap['data_boundaries'][stage])==set(statuses)
   assert all(isinstance(v,int) and v>=0 for v in snap['data_boundaries'][stage].values())
 for left,right in zip(snapshots,snapshots[1:]):
  assert right['coordinator_rejected']>=left['coordinator_rejected']
  assert right['data_done_false']>=left['data_done_false']
  for stage in stages:
   assert all(right['data_boundaries'][stage][k]>=left['data_boundaries'][stage][k] for k in statuses)
 e['cold_rejected_and_data_done']=[{'name':snap['name'],'coordinator_rejected':snap['coordinator_rejected'],'data_done_false':snap['data_done_false'],'data_boundaries':snap['data_boundaries']} for snap in snapshots]
 e['measurement_data_boundary_deltas']={stage:{k:post['data_boundaries'][stage][k]-pre['data_boundaries'][stage][k] for k in statuses} for stage in stages}
 e['measurement_coordinator_rejected_delta']=post['coordinator_rejected']-pre['coordinator_rejected']
 e['measurement_data_done_false_delta']=post['data_done_false']-pre['data_done_false']
 e['measurement_unclassified_control_or_other_rejected_delta']=e['measurement_coordinator_rejected_delta']-e['measurement_data_done_false_delta']
 assert e['measurement_unclassified_control_or_other_rejected_delta']>=0
 e['measurement_action_false_status_OK']=e['measurement_data_boundary_deltas']['action_complete_false']['OK']
 e['data_probe_scope']='Data only; synchronous admission distinct from accepted owner callback; ActionFalse/OK is builderfalse under successful Authority batch. Different stages/requests may describe the same Data job; never add to claim unique failures. Control/token0 and other exceptions remain unclassified.'
 # RT, MONO and RAW are recorded without changing any clock. RAW is not an external reference.
 def summarize_clock_rows(rows):
  if len(rows)<2:return {'samples':len(rows)}
  pairs=list(zip(rows,rows[1:]))
  return {'samples':len(rows),'first_mono_ns':rows[0][1],'last_mono_ns':rows[-1][1],
   'realtime_delta_ns':rows[-1][0]-rows[0][0],'monotonic_delta_ns':rows[-1][1]-rows[0][1],
   'raw_delta_ns':rows[-1][2]-rows[0][2],
   'rt_minus_mono_first_ns':rows[0][3],'rt_minus_mono_last_ns':rows[-1][3],
   'rt_minus_mono_cumulative_change_ns':rows[-1][3]-rows[0][3],
   'rt_minus_mono_min_step_ns':min(b[3]-a[3] for a,b in pairs),
   'rt_minus_mono_max_step_ns':max(b[3]-a[3] for a,b in pairs),
   'mono_minus_raw_first_ns':rows[0][4],'mono_minus_raw_last_ns':rows[-1][4],
   'mono_minus_raw_cumulative_change_ns':rows[-1][4]-rows[0][4],
   'mono_minus_raw_min_step_ns':min(b[4]-a[4] for a,b in pairs),
   'mono_minus_raw_max_step_ns':max(b[4]-a[4] for a,b in pairs),
   'mono_minus_raw_rate_difference_percent':100*((rows[-1][1]-rows[0][1])/(rows[-1][2]-rows[0][2])-1) if rows[-1][2]>rows[0][2] else None}
 e['raw_clock_all_run']=summarize_clock_rows(clock.rows)
 e['raw_clock_S1_minus_S0_window']=summarize_clock_rows([row for row in clock.rows if pre['mono_ns']<=row[1]<=post['mono_ns']])
 e['raw_clock_original_capture_window']=summarize_clock_rows([row for row in clock.rows if pre['mono_ns']<=row[1]<=profile['original_driver_capture_mono_ns']])
 e['clock_interpretation']='Differences between real clocks only; neither MONOTONIC_RAW nor any other sampled clock is an external truth. Wall steps are preserved; confounded results are not causal performance comparisons.'

 e["inclusive_phase_owner_cpu_percent"]={r["phase"]:100*r["thread_cpu_ns"]/owner_cpu for r in table if "sampled_1_in_64" not in r["phase"]}
 e["inclusive_percent_warning"]="Individual shares against owner total; children overlap parents. Do not add all phase shares. Eligible sampled CPU is reported only as sampled and not scaled."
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

#!/usr/bin/env python3
"""New supervisor: process TGIDs and thread TIDs are separate identities."""
from pathlib import Path
import argparse,subprocess,os,time,json,hashlib,signal,csv,datetime,traceback
R=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness");C=Path(__file__).resolve().parent
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=argparse.ArgumentParser();a.add_argument("--commit",required=True);a.add_argument("--mode",choices=["release","trace"],default="release");a.add_argument("--profile",choices=["smoke","formal"],default="smoke");a.add_argument("--build-dir",type=Path,required=True);args=a.parse_args()
plan=json.loads((C/"plan.json").read_text());built=json.loads((args.build_dir/"evidence.json").read_text());elf=Path(built["ELF"])
O=C/("supervised-"+args.mode+"-"+args.profile+"-"+datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S"));O.mkdir()
E={"status":"PREFLIGHT","source_commit":args.commit,"formal_slo":False,"forced":False,"guard_seconds":300,
   "original_helper_argv":["OUTPUT","--"+args.profile],"profile":args.profile,"diagnostic_only":args.mode=="trace","supervisor_version":"TGID-aware-v2","build":str(args.build_dir)}
P=None;leaders={};threads={}
tracked={**built["dependencies"],**built["artifacts"],**built["map_LOAD_SHA"],**built["DSOs"],**plan["immutable_files"]}
tracked.update({str(C/p):v for p,v in plan["prepared_files"].items()})
assert sha(C/"plan.json")==built["plan_sha"]
tracked[str(C/"plan.json")]=built["plan_sha"]
def save():(O/"evidence.json").write_text(json.dumps(E,indent=2)+"\n")
def stable():
 assert args.commit==plan["target_commit"],"unapproved commit pin"
 assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=R,text=True).strip()==args.commit
 assert not subprocess.check_output(["git","status","--porcelain"],cwd=R,text=True).strip()
 for p,v in tracked.items():assert sha(p)==v,p
 for p,v in plan["expected_fix_source_sha"].items():assert sha(R/p)==v,p
 assert not any(os.environ.get(k) for k in ["LD_PRELOAD","LD_AUDIT","ARENA_CLOCKSHIM","CLOCKSHIM"])
def info(pid):
 try:
  d=Path("/proc",str(pid));status=(d/"status").read_text().splitlines()
  tgid=int(next(x.split()[1] for x in status if x.startswith("Tgid:")))
  stat=(d/"stat").read_text();s=stat[stat.rindex(")")+2:].split()
  return {"pid":pid,"tgid":tgid,"pgid":int(s[2]),"sid":int(s[3]),"starttoken":int(s[19]),"exe":str((d/"exe").resolve())}
 except (OSError,ValueError,StopIteration):return None
def gone(x):
 now=info(x["pid"]);return now is None or (now["starttoken"],now["tgid"])!=(x["starttoken"],x["tgid"])
def groupgone(pgid):
 try:os.killpg(pgid,0);return False
 except ProcessLookupError:return True
def observe(pid):
 todo=[pid];visited=set()
 while todo:
  n=todo.pop()
  if n in visited:continue
  visited.add(n);x=info(n)
  if not x:continue
  # Never count a same-ELF worker thread as another native process.
  if x["pid"]!=x["tgid"]:
   threads[(x["tgid"],n,x["starttoken"])]=x;continue
  leaders[(n,x["starttoken"])]=x
  try:tasks=list(Path("/proc",str(n),"task").iterdir())
  except OSError:continue
  for t in tasks:
   z=info(int(t.name))
   if z:threads[(z["tgid"],z["pid"],z["starttoken"])]=z
   try:todo.extend(int(v) for v in (t/"children").read_text().split())
   except OSError:pass
def fields(log,prefix):
 rows=[x for x in log.splitlines() if x.startswith(prefix)]
 if len(rows)!=1:return None
 result={}
 for item in rows[0].split()[1:]:
  if "=" in item:
   k,v=item.split("=",1);result[k]=int(v) if v.isdigit() else v
 return result
try:
 assert built["status"]=="BUILT_NOT_RUN" and built["source_commit"]==args.commit and built["profile"]==args.profile
 assert built.get("diagnostic_only",False)==(args.mode=="trace")
 assert sha(elf)==built["ELF_sha"];stable()
 E["tracked_hashes"]=tracked
 E["fd_before"]=len(list(Path("/proc/self/fd").iterdir()));E["threads_before"]=len(list(Path("/proc/self/task").iterdir()))
 state=O/"state";state.mkdir()
 argv=[str(elf),str(state),"--"+args.profile];E["argv"]=argv
 with (O/"native.log").open("w") as log,(O/"clocks.csv").open("w",newline="") as clocks:
  w=csv.writer(clocks);w.writerow(["mono_before_ns","realtime_ns","raw_ns","mono_after_ns"])
  P=subprocess.Popen(argv,cwd=R,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  identity=info(P.pid)
  assert identity and identity["pid"]==identity["tgid"]==P.pid
  assert identity["pgid"]==identity["sid"]==P.pid and identity["exe"]==str(elf)
  E.update(status="RUNNING",popen_pid=P.pid,native_identity=identity);save()
  print(json.dumps({"status":"RUNNING","pid":P.pid,"tgid":identity["tgid"],"out":str(O)}),flush=True)
  end=time.monotonic()+300;nextscan=0
  while P.poll() is None:
   m0=time.monotonic_ns();rt=time.time_ns();raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW);m1=time.monotonic_ns();w.writerow([m0,rt,raw,m1])
   if time.monotonic()>=nextscan:observe(P.pid);nextscan=time.monotonic()+.1
   if time.monotonic()>=end:E["forced"]=True;os.killpg(P.pid,signal.SIGTERM);break
   time.sleep(.01)
  try:E["native_exit"]=P.wait(timeout=5)
  except subprocess.TimeoutExpired:E["forced"]=True;os.killpg(P.pid,signal.SIGKILL);E["native_exit"]=P.wait()
 E["observed_processes"]=list(leaders.values());E["observed_threads"]=list(threads.values())
 E["all_processes_gone"]=all(gone(x) for x in leaders.values())
 E["all_threads_gone"]=all(gone(x) for x in threads.values())
 E["group_gone"]=groupgone(P.pid)
 native=[x for x in leaders.values() if x["exe"]==str(elf)]
 assert native==[identity],native
 text=(O/"native.log").read_text()
 result=fields(text,"BRIDGE_RESULT ");capture=fields(text,"COHORT_CAPTURE ");auto=fields(text,"AUTOMATIC_INSTANCE ")
 hot=fields(text,"HOT_FINAL ");hot_capture=fields(text,"HOT_CAPTURE ")
 E.update(result=result,capture=capture,automatic_instance=auto,hot_final=hot,hot_capture=hot_capture)
 profile=plan["profiles"][args.profile];target=profile["actual_api_offer_target"]
 hot_ok=bool(hot and hot_capture and hot.get("offered")==hot.get("confirmed_in_window")==target and
  all(hot.get(k)==0 for k in ["gap","unresolved","generator_missed","unknown","boundary_unknown","outside_window"]) and
  hot.get("applied",0)>0 and hot.get("wal_admitted",0)>0 and
  all(hot_capture.get(k)==0 for k in ["duplicate","stale","conflict","not_member","invalid","worker_overload","domain_reject","malformed_receipt","unknown_receipts","audit_overflow"]))
 E["hot_observation_gate"]=hot_ok
 E["formal_remaining"]=plan["formal_remaining"]
 stable();E["stable"]=True
 E["fd_after"]=len(list(Path("/proc/self/fd").iterdir()));E["threads_after"]=len(list(Path("/proc/self/task").iterdir()))
 physical=bool(result and result.get("physical_closed")==1 and result.get("fd_before")==result.get("fd_after") and result.get("threads_before")==result.get("threads_after"))
 E["native_physical_close_proven"]=physical
 E["ungraceful_close"]=bool("CLOSE_FAILURE" in text)
 success=(hot_ok and E["native_exit"]==0 and not E["forced"] and physical and result.get("accepted")==1 and
          result.get("expected")==result.get("seen")==result.get("sample_count")==profile["normal_due"] and
          result.get("missing")==result.get("collector_errors")==result.get("observer_failures")==0 and
          result.get("callback_total")==result.get("auto_applied") and capture and capture.get("end_reached")==1 and
          auto and auto.get("worker_uuid_preserved")==1 and
          auto["T0_ns"]-auto["warm_start_ns"]==10000000000 and auto["T1_ns"]-auto["T0_ns"]==profile["measure_seconds"]*1000000000 and
          E["all_processes_gone"] and E["all_threads_gone"] and E["group_gone"] and
          E["fd_before"]==E["fd_after"] and E["threads_before"]==E["threads_after"])
 E["status"]=("HOT_SMOKE_OBSERVED_NOT_FORMAL" if args.profile=="smoke" else "FORMAL_CANDIDATE_REQUIRES_AUDIT") if success else "HOT_WORKLOAD_GAP_PRESERVED"
 E["strict_original_ACK_gate"]=success
 if args.mode=="trace":
  summary=fields(text,"PLAN_TRACE_SUMMARY ")
  rows=[x.split(',') for x in text.splitlines() if x.startswith("PLAN_TRACE_ROW,")]
  footer_ok=bool(summary and summary.get("count")==len(rows) and summary.get("capacity")==8192 and
   all(summary.get(k)==0 for k in ["overflow","foreign_threads","clock_errors"]) and
   summary.get("trace_schema")==4 and summary.get("row_fields")==23 and
   [x for x in text.splitlines() if x.startswith("PLAN_TRACE_HEADER,")]==[
    "PLAN_TRACE_HEADER,start_mono_ns,wall_ns,cpu_ns,commands,base_rooms,copies,copied_receipts,copied_inbox,entry_tid,exit_tid,copy_cpu_ns,copy_calls,valid_cpu_ns,valid_calls,encode_cpu_ns,encode_calls,receipt_cpu_ns,receipt_calls,inbox_cpu_ns,inbox_calls,room_wire_size_cpu_ns,room_wire_size_calls"] and
   all(len(x)==23 and all(v.isdigit() for v in x[1:]) and
       int(x[9])==int(x[10])==summary.get("owner_tid")==identity["tgid"] and
       int(x[11])+int(x[13])+int(x[15])+int(x[21])<=int(x[3]) and
       int(x[12])==int(x[6]) and
       int(x[17])+int(x[19])<=int(x[13]) and
       int(x[20])<=int(x[18])<=int(x[14]) and
       (int(x[18])>0 or int(x[17])==0) and
       (int(x[20])>0 or int(x[19])==0) and
       int(x[22])<=int(x[14])+int(x[16]) and
       (int(x[22])>0 or int(x[21])==0) for x in rows))
  E.update(trace_summary=summary,trace_rows=len(rows),trace_footer_valid=footer_ok)
  measurement_complete=(footer_ok and E["native_exit"] in [0,3] and not E["forced"] and physical and
   E["all_processes_gone"] and E["all_threads_gone"] and E["group_gone"] and
   E["fd_before"]==E["fd_after"] and E["threads_before"]==E["threads_after"])
  E["status"]="DIAGNOSTIC_RECORDED_NOT_SLO" if measurement_complete else "DIAGNOSTIC_GAP_PRESERVED"
except Exception as ex:
 E.update(status="SUPERVISOR_OR_NATIVE_GAP_PRESERVED",error=repr(ex));(O/"error.log").write_text(traceback.format_exc())
finally:
 if P and (P.poll() is None or not groupgone(P.pid)):
  E["forced"]=True
  try:os.killpg(P.pid,signal.SIGTERM)
  except ProcessLookupError:pass
  try:P.wait(timeout=5)
  except subprocess.TimeoutExpired:os.killpg(P.pid,signal.SIGKILL);P.wait()
 save();print(json.dumps({"status":E["status"],"out":str(O),"native_exit":E.get("native_exit"),"error":E.get("error")}),flush=True)
raise SystemExit(0 if E["status"] in ["HOT_SMOKE_OBSERVED_NOT_FORMAL","FORMAL_CANDIDATE_REQUIRES_AUDIT","DIAGNOSTIC_RECORDED_NOT_SLO"] else 1)

from pathlib import Path
import sys,json,secrets,time,hashlib,threading,http.client
D=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-first-real-public-profile")
a=json.loads((D/"active-materialization.json").read_text());spec=json.loads(Path(a["spec"]).read_text());M=Path(spec["fixture"]["repository"]);sys.path.insert(0,str(M/"tests/lobby"))
import PublicProcessFixture as fixture
import PublicCohort as cohort
cfg=spec["fixture"];cfg["capacity_environment"]["ARENA_LOBBY_RPC_IDLE_TIMEOUT_MS"]="200";root=Path("/home/wzt/ArenaServer/.cache")/("d35-setup-"+secrets.token_hex(4));cfg["root"]=root;cfg["observation_environment"]["ARENA_NORMAL_ACK_REPORT_DIR"]=str(root/"reports")
for k in ["repository","build","python","pg_bin","pg_share","pg_lib"]:cfg[k]=Path(cfg[k]) if cfg.get(k) is not None else None
R=D/("cohort-diagnostic-"+time.strftime("%Y%m%d-%H%M%S"));R.mkdir();E={"contrast":{"ARENA_LOBBY_RPC_IDLE_TIMEOUT_MS":"200; original100"},"scope":"actual public setup diagnosis only; not measured acceptance", "root":str(root),"fixed_errors":[]};guard=threading.Lock();f=c=None
health_stop=threading.Event();health_thread=None;E["health_transitions"]=[]
def observe():
 previous={}
 while not health_stop.is_set():
  for role in ["storage","auth","room-a","room-b","lobby","gateway"]:
   con=http.client.HTTPConnection("127.0.0.1",cfg["ports"][role+"-health"],timeout=.2)
   try:
    con.request("GET","/health/ready");reply=con.getresponse();body=json.loads(reply.read(32768));value={"status":reply.status,"ready":body.get("ready"),"dependency_ready":body.get("dependency_ready"),"probe_error":body.get("probe_error")}
    if value!=previous.get(role):
     E["health_transitions"].append(dict(role=role,at=time.monotonic(),value=value));previous[role]=value
   except Exception as ex:
    value={"exception":type(ex).__name__}
    if value!=previous.get(role):E["health_transitions"].append(dict(role=role,at=time.monotonic(),value=value));previous[role]=value
   finally:con.close()
  health_stop.wait(.02)
original=cohort.require
def require(value,message):
 if not value:
  with guard:
   if len(E["fixed_errors"])<16:E["fixed_errors"].append({"thread":threading.current_thread().name,"fixed_error":message})
 return original(value,message)
cohort.require=require
class Peer(cohort.PublicPeer):
 def rpc(self,*args,**kwargs):
  try:return super().rpc(*args,**kwargs)
  except Exception as ex:
   with guard:
    if len(E["fixed_errors"])<16:E["fixed_errors"].append({"thread":threading.current_thread().name,"message":args[0],"kind":type(ex).__name__,"errno":getattr(ex,"errno",None)})
   raise
try:
 f=fixture.PublicProcessFixture(fixture.FixtureConfig(**cfg));f.prepare();f.start();health_thread=threading.Thread(target=observe);health_thread.start();c=cohort.PublicCohort(f.seed,cfg["ports"]["gateway"],workers=4,peer_factory=Peer,deadline_monotonic=time.monotonic()+250);c.start();E["setup_pass"]=True
except BaseException as ex:E["failure_kind"]=type(ex).__name__
finally:
 health_stop.set()
 if health_thread is not None:health_thread.join()
 if c is not None:
  E.update(peers=len(c.peers),players=len(c.players),rooms=len(c.rooms),maintenance_failure=c._failure)
  try:c.close();E["cohort_closed"]=c.closed
  except BaseException as ex:E["cohort_close_kind"]=type(ex).__name__
 if f is not None:
  try:f.close();E["fixture_closed"]=f.closed
  except BaseException as ex:E["fixture_close_kind"]=type(ex).__name__
(R/"evidence.json").write_text(json.dumps(E,indent=2)+"\n")
print(json.dumps({"path":str(R/"evidence.json"),"sha256":hashlib.sha256((R/"evidence.json").read_bytes()).hexdigest(),"evidence":E}),flush=True)

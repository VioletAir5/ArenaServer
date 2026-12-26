from pathlib import Path
import subprocess,json,os,hashlib,time,traceback
D=Path(__file__).resolve().parent
a=json.loads((D/'public-candidate.json').read_text());R=Path(a['run']);sp=Path(a['spec']);root=Path(a['root'])
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
E=json.loads((R/'evidence.json').read_text());assert E['status']=='materialized_not_started' and sha(sp)==E['spec_sha256'] and not root.exists()
spec=json.loads(sp.read_text());M=Path(spec['fixture']['repository'])
def save():(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def birth(pid):
 try:return Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()[19]
 except FileNotFoundError:return None
# Read-only external sampler; business controller and hard gates are unchanged.
samples=[]; bindings=None; next_sample=0; sampling_errors=[0,0,0]
page_size=os.sysconf('SC_PAGE_SIZE'); clock_ticks=os.sysconf('SC_CLK_TCK')
def _sample_processes():
 global bindings,next_sample
 now=time.monotonic()
 if now<next_sample or len(samples)>=120:return
 next_sample=now+5
 if bindings is None:
  bp=root/'binding-2.json'
  if not bp.is_file():return
  try:
   bound=json.loads(bp.read_text())
   if bound.get('source_commit')!=spec['fixture']['source_commit'] or bound.get('artifact_pins')!=spec['fixture']['artifact_pins']:return
   roles=bound.get('roles')
   if type(roles) is not dict or set(roles)!=set(('storage','auth','room-a','room-b','lobby','gateway')):raise ValueError('invalid role set')
   pg=[row for row in bound['processes'] if row['role']=='postgres']
   if len(pg)!=1:raise ValueError('invalid postgres count')
   temporary=dict(roles);temporary['postgres']=pg[0]
   identities=set()
   for role,row in temporary.items():
    if type(row) is not dict or type(row.get('pid')) is not int or type(row.get('birth')) is not int or row['pid']<=0 or row['birth']<0:raise ValueError('invalid identity')
    identities.add((row['pid'],row['birth']))
   if len(identities)!=7:raise ValueError('duplicate identity')
   bindings=temporary
  except (OSError,ValueError,KeyError,TypeError):
   sampling_errors[0]=min(sampling_errors[0]+1,4294967295);return
 rows={}
 for role,row in bindings.items():
  pid=int(row['pid'])
  try:
   before=Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()
   if int(before[19])!=int(row['birth']) or before[0]=='Z':continue
   io={}
   for line in Path('/proc',str(pid),'io').read_text().splitlines():
    key,value=line.split(':',1)
    if key in ('read_bytes','write_bytes','syscw'):io[key]=int(value)
   after=Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()
   if int(after[19])!=int(row['birth']) or after[0]=='Z':continue
   rows[role]={'pid':pid,'birth':int(row['birth']),'utime_ticks':int(after[11]),'stime_ticks':int(after[12]),'threads':int(after[17]),'rss_pages':int(after[21]),'rss_bytes':int(after[21])*page_size,**io}
  except (OSError,ValueError,IndexError):
   sampling_errors[1]=min(sampling_errors[1]+1,4294967295);continue
 samples.append({'monotonic_seconds':now,'elapsed_seconds':(time.monotonic_ns()-E['started_ns'])/1e9,'roles':rows})
def sample_processes():
 try:_sample_processes()
 except Exception:
  # Sampling failure never escapes into the controller wait/reap path.
  sampling_errors[2]=min(sampling_errors[2]+1,4294967295)

# The Lobby-only observer reads fixed process metadata. Loss of an observation
# never changes controller ownership or its result.
thread_samples = []
thread_sampler_errors = 0
next_thread_sample_ns = 0

def task_stat(directory):
    with (directory / "stat").open("rb") as data:
        raw = data.read(8193)
    if len(raw) > 8192:
        raise ValueError("oversize proc stat")
    fields = raw.rsplit(b") ", 1)[1].split()
    return int(fields[19]), fields[0].decode(), int(fields[11]), int(fields[12])

def observe_lobby_threads():
    global next_thread_sample_ns, thread_sampler_errors
    started = time.monotonic_ns()
    if started < next_thread_sample_ns or len(thread_samples) >= 600:
        return
    next_thread_sample_ns = started + 1_000_000_000
    try:
        if bindings is None:
            return
        row = bindings["lobby"]
        process = Path("/proc", str(row["pid"]))
        if task_stat(process)[0] != row["birth"]:
            return
        realtime = time.time_ns()
        tasks = {}
        with os.scandir(process / "task") as iterator:
            for index, entry in enumerate(iterator):
                if index == 16:
                    raise ValueError("thread count over sampler bound")
                task = Path(entry.path)
                try:
                    first = task_stat(task)
                    with (task / "schedstat").open("rb") as data:
                        scheduler = data.read(256).split()
                    with (task / "io").open("rb") as data:
                        fields = dict(line.split(b":", 1) for line in data.read(1024).splitlines())
                    last = task_stat(task)
                    if first[0] != last[0] or last[1] == "Z":
                        continue
                    tasks[entry.name] = {
                        "birth": last[0], "state": last[1],
                        "user_ticks": last[2], "system_ticks": last[3],
                        "cpu_ns": int(scheduler[0]), "runnable_wait_ns": int(scheduler[1]),
                        "write_bytes": int(fields[b"write_bytes"]), "write_calls": int(fields[b"syscw"]),
                    }
                except FileNotFoundError:
                    continue
        if task_stat(process)[0] != row["birth"]:
            return
        thread_samples.append({
            "pid": row["pid"], "birth": row["birth"], "monotonic_before_ns": started,
            "realtime_ns": realtime, "monotonic_after_ns": time.monotonic_ns(), "threads": tasks,
        })
    except Exception:
        thread_sampler_errors = min(thread_sampler_errors + 1, 4294967295)

def save_thread_observations():
    try:
        path = R / "lobby-thread-samples.json"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as output:
            json.dump({
                "period_ns": 1000000000, "max_samples": 600, "max_threads": 16,
                "clock_ticks_per_second": clock_ticks, "errors": thread_sampler_errors,
                "samples": thread_samples,
            }, output, indent=2)
        E["external_lobby_thread_samples"] = {"path": str(path), "sha256": sha(path), "samples": len(thread_samples)}
    except Exception:
        E["external_lobby_thread_samples"] = {"write_failed": True, "samples": len(thread_samples)}

gateway_thread_samples = []
gateway_thread_sampler_errors = 0
next_gateway_thread_sample_ns = 0

def observe_gateway_threads():
    global next_gateway_thread_sample_ns, gateway_thread_sampler_errors
    started = time.monotonic_ns()
    if started < next_gateway_thread_sample_ns or len(gateway_thread_samples) >= 600:
        return
    next_gateway_thread_sample_ns = started + 1_000_000_000
    try:
        if bindings is None:
            return
        row = bindings["gateway"]
        process = Path("/proc", str(row["pid"]))
        if task_stat(process)[0] != row["birth"]:
            return
        realtime = time.time_ns()
        tasks = {}
        with os.scandir(process / "task") as iterator:
            for index, entry in enumerate(iterator):
                if index == 64:
                    raise ValueError("thread count over sampler bound")
                task = Path(entry.path)
                try:
                    first = task_stat(task)
                    with (task / "schedstat").open("rb") as data:
                        scheduler = data.read(256).split()
                    with (task / "io").open("rb") as data:
                        fields = dict(line.split(b":", 1) for line in data.read(1024).splitlines())
                    last = task_stat(task)
                    if first[0] != last[0] or last[1] == "Z":
                        continue
                    tasks[entry.name] = {
                        "birth": last[0], "state": last[1],
                        "user_ticks": last[2], "system_ticks": last[3],
                        "cpu_ns": int(scheduler[0]), "runnable_wait_ns": int(scheduler[1]),
                        "write_bytes": int(fields[b"write_bytes"]), "write_calls": int(fields[b"syscw"]),
                    }
                except FileNotFoundError:
                    continue
        if task_stat(process)[0] != row["birth"]:
            return
        gateway_thread_samples.append({
            "pid": row["pid"], "birth": row["birth"], "monotonic_before_ns": started,
            "realtime_ns": realtime, "monotonic_after_ns": time.monotonic_ns(), "threads": tasks,
        })
    except Exception:
        gateway_thread_sampler_errors = min(gateway_thread_sampler_errors + 1, 4294967295)

def save_gateway_thread_observations():
    try:
        path = R / "gateway-thread-samples.json"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as output:
            json.dump({
                "period_ns": 1000000000, "max_samples": 600, "max_threads": 64,
                "clock_ticks_per_second": clock_ticks, "errors": gateway_thread_sampler_errors,
                "samples": gateway_thread_samples,
            }, output, indent=2)
        E["external_gateway_thread_samples"] = {"path": str(path), "sha256": sha(path), "samples": len(gateway_thread_samples)}
    except Exception:
        E["external_gateway_thread_samples"] = {"write_failed": True, "samples": len(gateway_thread_samples)}

E.update(status='running',actual_run=True,root_owner_pid=os.getpid(),resources_before={'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))});save()
argv=[spec['fixture']['python'],'-B',str(M/'tests/lobby/PublicFairnessController.py'),'--spec',str(sp)]
E['argv']=argv
env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',PYTHONUNBUFFERED='1')
for k in ['LD_PRELOAD','LD_AUDIT']:env.pop(k,None)
fd=os.open(R/'controller.log',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
with os.fdopen(fd,'wb') as out:
 p=subprocess.Popen(argv,cwd=M,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=env)
 E.update(controller_pid=p.pid,controller_birth=birth(p.pid),started_ns=time.monotonic_ns());save()
 while p.poll() is None:
  E['elapsed_seconds']=(time.monotonic_ns()-E['started_ns'])/1e9
  sample_processes()
  observe_lobby_threads()
  observe_gateway_threads()
  if E['elapsed_seconds']>spec['fixture']['max_run_seconds']+120:E['guard_overrun_waiting_owned_cleanup']=True
  save();time.sleep(.5)
 E.update(rc=p.wait(),controller_reaped=True,controller_birth_remaining=birth(p.pid),elapsed_seconds=(time.monotonic_ns()-E['started_ns'])/1e9)
try:
 profile={'scope':'read-only external monotonic CPU/IO and5s sampledRSS; sampled RSS maximum is a lower bound, not exactpeak/leak/2MiB proof','max_samples':120,'period_seconds':5,'clock_ticks_per_second':clock_ticks,'page_size':page_size,'samples':samples,'sampling_error_counts':sampling_errors,'whole_observer_2MiB_verdict':None}
 pf=R/'process-samples.json'
 fd=os.open(pf,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
 with os.fdopen(fd,'w') as out:out.write(json.dumps(profile,indent=2)+chr(10))
 E['external_process_samples']={'path':str(pf),'sha256':sha(pf),'samples':len(samples),'sampling_error_counts':sampling_errors,'scope':profile['scope']}
except Exception:
 E['external_process_samples']={'write_failed':True,'samples':len(samples),'sampling_error_counts':sampling_errors,'scope':'incomplete external observation; original business evidence unaffected'}
save_thread_observations()
save_gateway_thread_observations()
E['controller_log_sha256']=sha(R/'controller.log')
result=root/'public-fairness-result.json'
if result.is_file():E['public_result']=json.loads(result.read_text());E['public_result_sha256']=sha(result)
E['resources_after']={'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
E['status']='controller_exited_requires_evidence_audit';save()
print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'rc':E['rc'],'elapsed':E['elapsed_seconds'],'result_exists':result.exists()}),flush=True)

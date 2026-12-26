#!/usr/bin/env python3
"""Run only after explicit Root authorization. Attaches solely to its own newly spawned child."""
from pathlib import Path
import argparse,hashlib,json,os,re,selectors,signal,subprocess,sys,time,traceback
C=Path(__file__).resolve().parent
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=argparse.ArgumentParser();a.add_argument('--out-dir',required=True,type=Path);args=a.parse_args();O=args.out_dir.resolve();O.mkdir(exist_ok=False)
plan=json.loads((C/'probe-plan.json').read_text());E={'status':'PREFLIGHT','diagnostic_only':True,'performance_slo':False,'forced':False};target=recorder=None;owned=[]
def save():(O/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def info(pid):
 try:
  p=Path('/proc',str(pid));stat=(p/'stat').read_text();fields=stat[stat.rindex(')')+2:].split();status=(p/'status').read_text().splitlines()
  return {'pid':pid,'tgid':int(next(x.split()[1] for x in status if x.startswith('Tgid:'))),'pgid':int(fields[2]),'sid':int(fields[3]),'starttoken':int(fields[19]),'exe':str((p/'exe').resolve())}
 except (FileNotFoundError,ProcessLookupError):return None
def same(x):
 now=info(x['pid']);return bool(now and now['starttoken']==x['starttoken'] and now['tgid']==x['tgid'])
def register(p,role):
 x=info(p.pid);assert x and x['pid']==x['tgid']==x['pgid']==x['sid']==p.pid
 x['role']=role;owned.append(x);return x
def target_event(timeout):
 selector=selectors.DefaultSelector();selector.register(target.stdout,selectors.EVENT_READ)
 try:
  if not selector.select(timeout):raise TimeoutError('target event timeout')
  line=target.stdout.readline();targetlog.write(line);targetlog.flush();return json.loads(line)
 finally:selector.close()
try:
 for p,v in plan['prepared_files'].items():assert sha(C/p)==v,p
 assert sha(plan['perf_path'])==plan['perf_sha']
 targetlog=(O/'target.log').open('w')
 target=subprocess.Popen([sys.executable,'-I','-S',str(C/'capability-child.py'),str(O)],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1,start_new_session=True)
 target_id=register(target,'owned_capability_target');ready=target_event(2)
 assert ready['event']=='READY' and ready['pid']==target.pid and ready['starttoken']==target_id['starttoken']
 assert target_id['exe']==str(Path(sys.executable).resolve())
 E['target']=target_id;E['readiness']=ready;save()
 argv=[plan['perf_path'],'record','-e','cpu-clock:u','-F','99','--call-graph','dwarf,8192','-m','64','--max-size=1M','-o',str(O/'perf.data'),'-p',str(target.pid)]
 with (O/'perf-record.log').open('w') as log:
  assert same(target_id)
  recorder=subprocess.Popen(argv,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  recorder_id=register(recorder,'owned_perf_recorder');E.update(perf_argv=argv,recorder=recorder_id);save()
  time.sleep(.15)
  if recorder.poll() is not None:raise RuntimeError('perf exited before target CPU loop')
  (O/'go').write_text('go\n');done=target_event(4)
  assert done['event']=='CPU_DONE';E['target_cpu_done']=done
  assert same(target_id),'target disappeared while sampling'
  # Attach mode: stop ONLY our recorder, never the target/group.
  if recorder.poll() is None:
   assert same(recorder_id);os.kill(recorder.pid,signal.SIGINT)
  E['perf_rc']=recorder.wait(timeout=3)
  E['target_alive_after_recorder_exit']=same(target_id)
  assert E['target_alive_after_recorder_exit'],'recorder exit affected owned target'
  assert E['perf_rc'] in [0,130],E['perf_rc']
 (O/'release').write_text('release\n');exiting=target_event(2);assert exiting['event']=='EXITING';E['target_exit_event']=exiting
 E['target_rc']=target.wait(timeout=2);targetlog.close();assert E['target_rc']==0
 data=O/'perf.data';E['perf_data_bytes']=data.stat().st_size
 assert 0<E['perf_data_bytes']<=plan['probe_data_accept_limit_bytes'],'record output exceeds declared acceptance cap'
 report=[plan['perf_path'],'script','-i',str(data),'--max-stack','16','--show-lost-events']
 decoded=subprocess.run(report,capture_output=True,text=True,timeout=5,start_new_session=True)
 E['decode_argv']=report;E['decode_rc']=decoded.returncode;assert decoded.returncode==0
 text=decoded.stdout;assert len(text.encode())<=4*1024*1024,'decoded report exceeds4MiB cap'
 (O/'perf-script.txt').write_text(text);(O/'perf-script.stderr').write_text(decoded.stderr)
 samples=0;resolved=0;maxdepth=0;depth=0
 for line in text.splitlines():
  if 'cpu-clock' in line:
   maxdepth=max(maxdepth,depth);depth=0;samples+=1
  elif not line.strip():
   maxdepth=max(maxdepth,depth);depth=0
  elif re.match(r'\s*[0-9a-f]+\s',line):
   depth+=1
   if '[unknown]' not in line:resolved+=1
 maxdepth=max(maxdepth,depth)
 E.update(sample_headers=samples,resolved_frame_lines=resolved,max_stack_depth=maxdepth,lost_event_text_detected=('PERF_RECORD_LOST' in text or 'lost' in decoded.stderr.lower()))
 assert samples>0 and resolved>=2 and maxdepth>=2,'user stack samples not sufficient'
 E['identities_gone']={x['role']:not same(x) for x in owned}
 assert all(E['identities_gone'].values())
 E['status']='OWNED_CHILD_USER_DWARF_CAPABILITY_PASS_NOT_SLO'
except Exception as error:
 E.update(status='CAPABILITY_GAP_PRESERVED',error=repr(error));(O/'error.log').write_text(traceback.format_exc())
finally:
 for p in [recorder,target]:
  if p and p.poll() is None:
   x=next((x for x in owned if x['pid']==p.pid),None)
   if x and same(x):
    E['forced']=True;os.killpg(p.pid,signal.SIGTERM)
    try:p.wait(timeout=2)
    except subprocess.TimeoutExpired:
     if same(x):os.killpg(p.pid,signal.SIGKILL)
     p.wait(timeout=2)
 E['cleanup_gone']={x['role']:not same(x) for x in owned}
 save();print(json.dumps({'status':E['status'],'out':str(O),'error':E.get('error'),'forced':E['forced'],'cleanup_gone':E['cleanup_gone']}),flush=True)
raise SystemExit(0 if E['status']=='OWNED_CHILD_USER_DWARF_CAPABILITY_PASS_NOT_SLO' and not E['forced'] else 1)

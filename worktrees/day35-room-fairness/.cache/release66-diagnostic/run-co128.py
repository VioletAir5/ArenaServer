from pathlib import Path
import argparse,subprocess,json,hashlib,os,time,resource,threading,csv,shlex,sys
root=Path(__file__).resolve().parents[2];cache=Path(__file__).resolve().parent;BASE='66a26858dd4a14df23fe5bf37a4d9c17e14be28a'
parser=argparse.ArgumentParser();parser.add_argument('stage',choices=['build-helper','diagnose']);parser.add_argument('--out');args=parser.parse_args()
parent=cache/'release66-20261106-005457';out=Path(args.out).resolve() if args.out else cache/('co128-'+time.strftime('%Y%m%d-%H%M%S'));assert out.is_relative_to(cache) and out!=cache
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
pmeta=json.loads((parent/'evidence.json').read_text());prior=json.loads((parent/'build-audit.json').read_text());assert pmeta['sanity_passed']==22 and pmeta['source_commit']==BASE
plan=json.loads((cache/'co128-plan.json').read_text());sourcecache=cache/'native-release66-co128-manual2s.cpp';assert sha(sourcecache)==plan['helper_sha_after'];assert sourcecache.read_bytes().replace(b'co.maxInflight=128;',b'co.maxInflight=16;',1)==(cache/'native-release66-manual2s.cpp').read_bytes()
def clean_and_parent_stable():
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()==BASE
 assert not subprocess.check_output(['git','status','--porcelain=v1','--untracked-files=all'],cwd=root,text=True)
 assert all(sha(root/p)==v for p,v in pmeta['source_archive_hashes'].items())
 for name in ['libraries','dependencies','external','binaries']:assert all(sha(p)==v for p,v in prior[name].items()),name
 assert all(sha(v['source'])==v['source_sha'] and sha(v['object'])==v['object_sha'] and sha(v['dependency_file'])==v['dependency_sha'] for v in prior['translation_units'])
 assert sha(parent/'native-release66-manual2s.cpp')==prior['helper_source_sha'] and sha(parent/'helper.o')==prior['helper_object_sha']
 for key,value in os.environ.items():
  if key=='LD_PRELOAD' or key.startswith(('ARENA_TEST_CLOCK','ARENA_CLOCK_')):assert not value,key
clean_and_parent_stable()
if args.stage=='build-helper':
 assert not out.exists();out.mkdir();e={'source_commit':BASE,'source_scope':'Co16->128 single literal only; same current66Release closure; not fullService configuration parity','parent':str(parent),'parent_audit_sha':sha(parent/'build-audit.json'),'parent_evidence_sha':sha(parent/'evidence.json'),'parent_sanity_passed':22,'runner_sha':sha(__file__),'plan':plan,'commands':[],'forced':False,'formal_slo':False,'p99_ms':None}
else:
 e=json.loads((out/'evidence.json').read_text());assert e['runner_sha']==sha(__file__) and e['parent_audit_sha']==sha(parent/'build-audit.json') and e['parent_evidence_sha']==sha(parent/'evidence.json')
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def no_core():resource.setrlimit(resource.RLIMIT_CORE,(0,0))
def run(label,command,cwd=root,allowed=(0,)):
 row={'label':label,'command':list(map(str,command)),'cwd':str(cwd)};start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(command,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,preexec_fn=no_core);row['pid']=p.pid;e['commands'].append(row);save();print(json.dumps({'stage':label,'pid':p.pid,'out':str(out)}),flush=True);rc=p.wait()
 row.update(rc=rc,seconds=time.monotonic()-start,pid_gone=not Path('/proc',str(p.pid)).exists());save();assert rc in allowed,(label,rc)
 return rc
def stable_variant():
 clean_and_parent_stable();assert all(sha(p)==v for p,v in e['variant_artifacts'].items())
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
try:
 if args.stage=='build-helper':
  source=out/'native-release66-co128-manual2s.cpp';source.write_bytes(sourcecache.read_bytes());command=prior['helper_compile_command'][:]
  for old,new in [(str(parent/'native-release66-manual2s.cpp'),str(source)),(str(parent/'helper.o'),str(out/'helper.o')),(str(parent/'helper.o.d'),str(out/'helper.o.d'))]:assert old in command;command=[new if v==old else v for v in command]
  assert '-O3' in command and '-DNDEBUG' in command and not any('-fsanitize' in v for v in command)
  run('compile-helper',command)
  link=prior['helper_link_command'][:]
  assert str(parent/'helper.o') in link and str(parent/'helper') in link
  link=[str(out/'helper.o') if v==str(parent/'helper.o') else str(out/'helper') if v==str(parent/'helper') else v for v in link]
  assert not any('gtest' in v or '--wrap=' in v for v in link)
  run('link-helper',link,cwd=Path(pmeta['link_derivation']['cwd']))
  run('nm-helper',['nm','-C',str(out/'helper')]);symbols=(out/'nm-helper.log').read_text()
  for name in ['ReplayArchiver::ReplayArchiver','RoomWorker::RoomWorker','LobbyAuthority::LobbyAuthority','RoomCoordinator::RoomCoordinator']:assert name in symbols,name
  assert 'testing::Test' not in symbols and '__wrap_fdatasync' not in symbols
  deps={}
  for v in shlex.split((out/'helper.o.d').read_text().replace('\\\n',' ').split(':',1)[1]):
   p=Path(v);p=p if p.is_absolute() else root/p
   if p.is_file():deps[str(p.resolve())]=sha(p)
  run('ldd-helper',['ldd',str(out/'helper')]);external={v:sha(v) for line in (out/'ldd-helper.log').read_text().splitlines() for v in line.split() if v.startswith('/') and Path(v).is_file()}
  assert not any('libubsan' in p or 'libasan' in p or 'libtsan' in p for p in external)
  e['compile_command']=command;e['link_command']=link;e['variant_artifacts']=deps|external|{str(out/v):sha(out/v) for v in ['helper','helper.o','helper.o.d']};e['helper_sha']=sha(out/'helper');e['stage']='Co128 helper built; waiting single diagnostic release';stable_variant();save();print(json.dumps({'stage':e['stage'],'out':str(out),'helper_sha':e['helper_sha'],'product_rebuild':False}),flush=True)
 else:
  assert e['stage']=='Co128 helper built; waiting single diagnostic release' and not e.get('native_pid');stable_variant();state=out/'measurement';assert not state.exists();state.mkdir();clock=Clocks();clock.start()
  try:
   with (out/'run.log').open('w') as log:
    child=subprocess.Popen([str(out/'helper'),str(state)],cwd=root,stdout=log,stderr=subprocess.STDOUT,preexec_fn=no_core);e['native_pid']=child.pid;save();print(json.dumps({'stage':'Co128 single diagnostic live','pid':child.pid,'out':str(out)}),flush=True);rc=child.wait()
  finally:e['raw_clocks']=clock.finish();save()
  e['native_exit']=rc;e['pid_gone']=not Path('/proc',str(child.pid)).exists();lines=[v for v in (out/'run.log').read_text().splitlines() if v.startswith(('PROCESS ','BOOTSTRAP_COMPLETE','WARMUP ','MEASUREMENT ','ACTUAL_STATE ','PHYSICAL_BARRIER ','ARCHIVE_CLOSED ','RESULT ','CLOSE_FAILURE ','DIAGNOSTIC_ERROR '))];e['summary_lines']=lines;result={}
  for line in lines:
   if line.startswith('RESULT '):result={k:int(v) if v.isdigit() else v for k,v in (x.split('=',1) for x in line.split()[1:])}
  e['result']=result;e['physical_close_proved']=bool(result.get('closed')==1 and any(v.startswith('PHYSICAL_BARRIER proven=1') for v in lines));e['fd_thread_baseline_returned']=bool(result and result.get('fd_before')==result.get('fd_after') and result.get('threads_before')==result.get('threads_after'))
  if e['physical_close_proved']:
   decoder=(root/'.cache/day35-fairness/audit-component-wal.py').read_text();needle="assert run.is_relative_to(root/'.cache/day35-fairness')";assert needle in decoder;decoder=decoder.replace(needle,"assert run.is_relative_to(root/'.cache/release66-diagnostic')");p=out/'audit-component-wal.py';p.write_text(decoder);run('offline-wal-audit',[sys.executable,str(p),str(state)]);e['wal_audit']=json.loads((state/'offline-wal-summary.json').read_text())
  stable_variant();e['stage']='single Co128 manual2s diagnostic terminal';save();print(json.dumps({'out':str(out),'native_exit':rc,'result':result,'physical_close':e['physical_close_proved'],'p99_ms':None,'formal_slo':False}),flush=True);sys.exit(rc if rc else (0 if e['physical_close_proved'] and e['fd_thread_baseline_returned'] else 3))
except BaseException as ex:
 if isinstance(ex,SystemExit):raise
 e['stage']='ToolGap/failure; no automatic retry';e['error']=repr(ex);save();raise
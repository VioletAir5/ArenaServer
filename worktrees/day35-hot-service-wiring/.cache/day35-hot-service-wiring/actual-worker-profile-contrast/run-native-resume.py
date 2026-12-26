from pathlib import Path
import subprocess,json,hashlib,time,os,signal,traceback,xml.etree.ElementTree as ET,shlex,re
D=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-hot-service-wiring/.cache/day35-hot-service-wiring/actual-worker-profile-contrast')
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
spec=json.loads((D/'source-review.json').read_text())
R=D/('native-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()));R.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def snap():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
E={'status':'running','scope':'Unscored cache-only FLOWdiagnostic original1s/8s/1001. Notformalperformance/acceptance','source_manifest_sha256':sha(D/'source-review.json'),'source_pins':spec['source_pins'],'commands':[],'resources_before':snap(),'PG':False,'servicefault':False,'formalDay35':False}
def save():(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def check():
 for f,h in spec['source_pins'].items():assert sha(D/f)==h
 for f,h in spec['original_pins'].items():assert sha(f)==h
 for original in ['services/lobby/src/RoomCoordinator.cpp','services/room/worker/src/RoomWorker.cpp']:
  canonical=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')/original
  assert sha(M/original)==sha(canonical)
def groupgone(pid):
 try:os.killpg(pid,0);return False
 except ProcessLookupError:return True
def run(name,argv,cwd,timeout,allowed=(0,),env=None):
 row={'name':name,'argv':list(map(str,argv)),'cwd':str(cwd)};E['commands'].append(row);save()
 with (R/(name+'.log')).open('wb') as out:
  p=subprocess.Popen(row['argv'],cwd=cwd,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=env)
  row.update(pid=p.pid,birth=Path('/proc',str(p.pid),'stat').read_text().split(') ',1)[1].split()[19]);save()
  try:row['rc']=p.wait(timeout=timeout)
  except BaseException:
   if not groupgone(p.pid):os.killpg(p.pid,signal.SIGTERM)
   p.wait(timeout=5);raise
 row.update(reaped=True,group_gone=groupgone(p.pid),log_sha256=sha(R/(name+'.log')));save()
 log=(R/(name+'.log')).read_text(errors='replace')
 assert row['rc'] in allowed and row['group_gone'],(name,row['rc'],str(R/(name+'.log')),log[-5000:])
 assert 'runtime error:' not in log
 return log
save()
try:
 check()
 E['link_inputs']={}
 link=spec['compile_and_link_ROOT_ONLY'][-1]
 for a in link['argv']:
  p=Path(a) if a.startswith('/') else Path(link['cwd'])/a
  if p.is_file() and p.suffix in ['.a','.so','.1','.2','.3','.4','.8','.12']:E['link_inputs'][str(p.resolve())]=sha(p)
 E['tracked_diff_sha256']=hashlib.sha256(subprocess.check_output(['git','diff'],cwd=M)).hexdigest()
 assert sha(D/'diagnostic-tests')=='229853bacbb02a88697d0bb9b981aec8e76f95413fc6b853e1f46bb582f1f70b'
 assert sha(D/'link.map')=='df417f134b27b1127f67a312ac602f099e87e75d72e4d2569f2f10f36100d3a7'
 E['build_reused_from']={'evidence':'/home/wzt/ArenaServer/.cache/worktrees/day35-hot-service-wiring/.cache/day35-hot-service-wiring/actual-worker-profile-contrast/native-20261117-230251-456031/evidence.json','sha256':'9aaa0da0860db835e39da956d852b2c73f5656a065b35262d0d3fbe128ac044a'}
 linkmap=(D/'link.map').read_text()
 E['link_map_sha256']=sha(D/'link.map')
 for member in ['libarena_lobby_room_coordinator.a(RoomCoordinator.cpp.o)','libarena_room_worker.a(RoomWorker.cpp.o)']:
  assert member not in linkmap,('oldobjectextracted',member)
 for obj in [a for a in spec['compile_and_link_ROOT_ONLY'][-1]['argv'] if a.endswith('.o')]:
  assert 'LOAD '+obj in linkmap,('missingexpectedobject',obj)
 elf=D/'diagnostic-tests';E['binary_sha256']=sha(elf)
 E['review_scope']='Rootsingle-variablecontrastreview plus independentflow-base fad379; noindependentreviewclaimfortheprofilechange'
 cmd=spec['run_ROOT_ONLY'];env=dict(os.environ,**cmd['environment']);assert not env.get('LD_PRELOAD')
 log=run('diagnostic',cmd['argv'],cmd['cwd'],cmd['timeout_seconds'],(0,1),env)
 xml=ET.parse(D/'diagnostic.xml').getroot();cases=xml.findall('.//testcase')
 assert len(cases)==1 and cases[0].get('name')=='RealWalSelectorsSurvivePublicTimeoutAndExportOneDrainedAlias'
 failures=xml.findall('.//failure')
 assert not xml.findall('.//skipped') and int(xml.get('disabled','0'))==0 and len(failures)<=1
 if failures:assert 'terminalCount(hotStatus(h).counts) == 1' in failures[0].get('message','') or 'terminalCount(hotStatus(h).counts) == 1' in (failures[0].text or '')
 assert 'FLOW_PHASE before-Harness-stop' in log and 'FLOW_RPC ' in log and 'FLOW_HEALTH ' in log
 E['original_case_passed']=not failures
 E['trace_lines']=[l for l in log.splitlines() if l.startswith('FLOW_')]
 E['MD_closure']={}
 for d in D.glob('*.d'):
  names=shlex.split(d.read_text().replace('\\\n',' ').split(':',1)[1])
  E['MD_closure'][d.name]={s:sha(s) for s in names if Path(s).is_file()}
 check();assert sha(elf)==E['binary_sha256']
 assert E['tracked_diff_sha256']==hashlib.sha256(subprocess.check_output(['git','diff'],cwd=M)).hexdigest()
 for f,h in E['link_inputs'].items():assert sha(f)==h
 E['resources_after']=snap();assert E['resources_before']==E['resources_after']
 E['status']='diagnostic_completed_not_acceptance';save()
 print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'original_case_passed':E['original_case_passed'],'trace_lines':len(E['trace_lines'])}),flush=True)
except BaseException as exc:
 E.update(status='failed',error=repr(exc),traceback=traceback.format_exc(),resources_after=snap());save();raise

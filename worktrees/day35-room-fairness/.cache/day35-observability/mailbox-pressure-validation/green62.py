from pathlib import Path
import json,hashlib,subprocess,datetime,time,os,signal,re,traceback,shutil,xml.etree.ElementTree as ET
R=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');B=R/'build';C=Path(__file__).resolve().parent;redpath=Path((C/'active.txt').read_text());red=json.loads((redpath/'evidence.json').read_text());assert red['state']=='CAUSAL_ZERO_GETTER_RED_CONFIRMED_FORMAL62_NOT_RUN';sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();O=C/('green62-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));O.mkdir();raw=O/'raw-gtest';raw.mkdir();E={'state':'PREFLIGHT','out':str(O),'red_evidence':str(redpath/'evidence.json'),'red_evidence_sha':sha(redpath/'evidence.json'),'forced':False,'frozen3':red['frozen3'],'source_before':red['source_before'],'formal_before':red['formal_before'],'inputs_before':red['inputs_before'],'inventory_counts':red['inventory_counts'],'closure':red['closure']};save=lambda:(O/'evidence.json').write_text(json.dumps(E,indent=2)+'\n');fd=lambda:len(list(Path('/proc/self/fd').iterdir()));th=lambda:len(list(Path('/proc/self/task').iterdir()))
def stable():
 assert sha(redpath/'evidence.json')==E['red_evidence_sha']
 assert all(sha(R/p)==v for p,v in E['source_before'].items())
 assert all(sha(p)==v for p,v in E['formal_before'].items())
 assert all(sha(p)==v for p,v in E['inputs_before'].items())
try:
 stable();inv=subprocess.check_output(['ctest','--test-dir',str(B),'--show-only=json-v1'],cwd=R,text=True);(O/'inventory.json').write_text(inv);selected=[t for t in json.loads(inv)['tests'] if t.get('command') and Path(t['command'][0]).name in E['inventory_counts']];names=[t['name'] for t in selected];assert len(names)==62 and names==red['formal_registered'];assert not any(p['name']=='DISABLED' and p['value'] for t in selected for p in t.get('properties',[]));E['disabled']=0;E['registered']=names;E['fd_before']=fd();E['threads_before']=th();argv=['ctest','--test-dir',str(B),'--parallel','1','--verbose','--output-on-failure','--no-tests=error','--output-junit',str(O/'junit.xml'),'-R','^('+'|'.join(re.escape(n) for n in names)+')$'];env=os.environ.copy();env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1';env['GTEST_OUTPUT']='xml:'+str(raw)+'/';E['argv']=argv;E['environment']={k:env[k] for k in ['UBSAN_OPTIONS','GTEST_OUTPUT']};st=time.monotonic()
 with (O/'ctest.log').open('w') as log:
  child=subprocess.Popen(argv,cwd=R,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);E.update(state='FORMAL62_RUNNING',pid=child.pid,pgid=os.getpgid(child.pid));save();print(json.dumps({'stage':E['state'],'pid':child.pid,'pgid':E['pgid'],'out':str(O)}),flush=True)
  try:rc=child.wait(timeout=600)
  except subprocess.TimeoutExpired:
   E['forced']=True;os.killpg(child.pid,signal.SIGTERM)
   try:child.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
   rc=124
 E['rc']=rc;E['seconds']=time.monotonic()-st;E['pid_gone']=not Path('/proc',str(child.pid)).exists()
 try:os.killpg(child.pid,0);E['group_gone']=False
 except ProcessLookupError:E['group_gone']=True
 last=B/'Testing/Temporary/LastTest.log'
 if last.exists():shutil.copyfile(last,O/'LastTest.log')
 cases=ET.parse(O/'junit.xml').getroot().findall('.//testcase');assert len(cases)==62 and {t.attrib['name'] for t in cases}==set(names);failed=[t.attrib['name'] for t in cases if t.find('failure') is not None or t.find('error') is not None];skip=[t.attrib['name'] for t in cases if t.find('skipped') is not None];E['junit']={'total':62,'passed':62-len(failed)-len(skip),'failed':failed,'skipped':skip};rawcases=[]
 for p in raw.glob('*.xml'):rawcases.extend(ET.parse(p).getroot().findall('.//testcase'))
 assert len(rawcases)==62 and {t.attrib['classname']+'.'+t.attrib['name'] for t in rawcases}==set(names);E['raw_count']=62;E['properties']={}
 for case in rawcases:
  name=case.attrib['classname']+'.'+case.attrib['name']
  if name in red['causal_properties']:
   E['properties'][name]={p.attrib['name']:p.attrib['value'] for p in case.findall('.//property')};p=E['properties'][name];assert p['global_hot_jobs']==p['reported_hot_jobs']=='2'
   if 'SeparatesRooms' in name:assert p['global_jobs_after_new_incarnation']==p['reported_new_incarnation_jobs']=='3'
   else:assert p['global_jobs_after_stop']==p['reported_jobs_after_stop']=='1'
 stable();E['source_formal_inputs_RED_stable']=True;E['fd_after']=fd();E['threads_after']=th();E['owned_live_ELFs']=[];binaries={Path(t['command'][0]).resolve() for t in selected}
 for q in Path('/proc').iterdir():
  if q.name.isdigit():
   try:
    if (q/'exe').resolve() in binaries:E['owned_live_ELFs'].append(int(q.name))
   except OSError:pass
 assert E['fd_before']==E['fd_after'] and E['threads_before']==E['threads_after'];assert rc==0 and not failed and not skip and not E['forced'] and E['pid_gone'] and E['group_gone'] and not E['owned_live_ELFs'];E['state']='WORKER30_CO32_FORMAL62_GREEN'
except Exception as ex:E.update(state='FAILURE_PRESERVED_NO_RETRY',error=repr(ex));(O/'error.log').write_text(traceback.format_exc())
finally:save();print(json.dumps({'stage':E['state'],'out':str(O),'junit':E.get('junit'),'properties':E.get('properties'),'error':E.get('error')}),flush=True)

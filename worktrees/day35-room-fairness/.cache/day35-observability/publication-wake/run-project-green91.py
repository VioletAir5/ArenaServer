from pathlib import Path
import json,hashlib,subprocess,datetime,time,os,signal,re,shlex,traceback
import xml.etree.ElementTree as ET
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=Path(__file__).resolve().parent;b=r/'build';redpath=Path((c/'active-validation.txt').read_text().strip());prior=json.loads((redpath/'evidence.json').read_text());assert prior['state']=='CAUSAL_PRIVATE_RED_CONFIRMED_FORMAL_GREEN_NOT_RUN';m=json.loads((c/'source-manifest.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
out=c/('green-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));out.mkdir();raw=out/'raw-gtest';raw.mkdir()
e={'state':'GREEN91_PREFLIGHT','out':str(out),'source_manifest_sha':sha(c/'source-manifest.json'),'red_evidence':str(redpath/'evidence.json'),'red_evidence_sha':sha(redpath/'evidence.json'),'forced':False,'registered':prior['registered'],'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1','source_before':prior['source_before']}
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def groupgone(pid):
 try:os.killpg(pid,0);return False
 except ProcessLookupError:return True
fd=lambda:len(list(Path('/proc/self/fd').iterdir()));th=lambda:len(list(Path('/proc/self/task').iterdir()))
def source():return {p:sha(r/p) for p in e['source_before']}
def closure():
 result={};deps={}
 for target in ['arena_lobby_authority_tests','arena_lobby_room_coordinator_tests']:
  binary=b/'tests/lobby'/target;link=binary.parent/'CMakeFiles'/f'{target}.dir/link.txt';paths=[binary,link]
  for arg in shlex.split(link.read_text()):
   if arg.endswith('.a') or '.so' in arg:
    p=Path(arg) if Path(arg).is_absolute() else (binary.parent/arg).resolve()
    if p.is_file():paths.append(p)
  for path in re.findall(r'(/[^\s()]+)',subprocess.check_output(['ldd',str(binary)],text=True)):
   p=Path(path)
   if p.is_file():paths.append(p.resolve())
  result.update({str(p):sha(p) for p in paths})
 for row in prior['actual_compilations']:
  for k in ['object','dep']:result[row[k]]=sha(row[k])
  deps.update({p:sha(p) for p in row['actual_deps']})
 return {'artifacts':result,'actual_inputs':deps}
try:
 assert source()==e['source_before'];assert all(sha(r/p)==v for p,v in m['after'].items());e['before_tests']=closure();assert e['before_tests']==prior['formal_green_after_red']
 inv=subprocess.check_output(['ctest','--test-dir',str(b),'--show-only=json-v1'],cwd=r,text=True);(out/'inventory.json').write_text(inv)
 names=[]
 for target,count in [('arena_lobby_authority_tests',61),('arena_lobby_room_coordinator_tests',30)]:
  actual=[x['name'] for x in json.loads(inv)['tests'] if x.get('command') and x['command'][0]==str(b/'tests/lobby'/target)];assert actual==e['registered'][target] and len(actual)==count;names+=actual
 assert len(names)==len(set(names))==91
 oldnames=[];pattern=r'\bTEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)'
 preserved={}
 for file,count in [('tests/lobby/LobbyAuthorityTest.cpp',57),('tests/lobby/RoomCoordinatorTest.cpp',27)]:
  old=subprocess.check_output(['git','show','HEAD:'+file],cwd=r,text=True);current=(r/file).read_text();oldlist=['.'.join(x) for x in re.findall(pattern,old)];assert len(oldlist)==count and set(oldlist)<=set(names)
  first=re.search(r'\bTEST(?:_F)?\s*\(',old).start();nowfirst=re.search(r'\bTEST(?:_F)?\s*\(',current).start();preserved[file]=current[nowfirst:].startswith(old[first:].rstrip());assert preserved[file],file;oldnames+=oldlist
 e['old84_body_prefixes_exact']=preserved;e['old84']=oldnames;e['selected']=names
 args=['ctest','--test-dir',str(b),'--parallel','1','--output-on-failure','--no-tests=error','--output-junit',str(out/'junit.xml'),'-R','^('+'|'.join(re.escape(n) for n in names)+')$'];env=os.environ.copy();env['UBSAN_OPTIONS']=e['UBSAN_OPTIONS'];env['GTEST_OUTPUT']='xml:'+str(raw)+'/'
 e['fd_before']=fd();e['threads_before']=th();e['argv']=args;e['GTEST_OUTPUT']=env['GTEST_OUTPUT'];start=time.monotonic()
 with (out/'ctest.log').open('w') as log:
  p=subprocess.Popen(args,cwd=r,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);e['pid']=p.pid;e['state']='GREEN91_CTEST_RUNNING';save();print(json.dumps({'stage':'GREEN91_CTEST_LIVE','pid':p.pid,'out':str(out)}),flush=True)
  try:rc=p.wait(timeout=300)
  except subprocess.TimeoutExpired:
   e['forced']=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
 e['rc']=rc;e['seconds']=time.monotonic()-start;e['pid_gone']=not Path('/proc',str(p.pid)).exists();e['group_gone']=groupgone(p.pid)
 cases=ET.parse(out/'junit.xml').getroot().findall('.//testcase');assert len(cases)==91 and {x.attrib['name'] for x in cases}==set(names)
 failed=[x.attrib['name'] for x in cases if x.find('failure') is not None or x.find('error') is not None];skipped=[x.attrib['name'] for x in cases if x.find('skipped') is not None];e['junit']={'total':91,'passed':91-len(failed)-len(skipped),'failed':failed,'skipped':skipped}
 rawcases=[]
 for path in raw.glob('*.xml'):
  rawcases.extend((path,x) for x in ET.parse(path).getroot().findall('.//testcase'))
 assert len(rawcases)==91 and {x.attrib['classname']+'.'+x.attrib['name'] for _,x in rawcases}==set(names)
 case=m['causal_red']['test'];matching=[(path,x) for path,x in rawcases if x.attrib['classname']+'.'+x.attrib['name']==case];assert len(matching)==1
 path,tc=matching[0];props={x.attrib['name']:x.attrib['value'] for x in tc.findall('./properties/property')};e['causal_green_raw']=str(path);e['causal_green_properties']=props
 assert tc.find('failure') is None and props['actual_applied_before_poll'] in ['1','true']
 ctor=int(props['coordinator_constructor_before_ns']);earliest=int(props['first_poll_earliest_due_ns']);observed=int(props['tick_observed_ns']);assert earliest-ctor==100000000 and ctor<observed<earliest;e['causal_before_poll_margin_ns']=earliest-observed
 e['after_tests']=closure();e['artifacts_stable']=e['before_tests']==e['after_tests'];e['source_stable']=source()==e['source_before'];e['red_evidence_stable']=sha(redpath/'evidence.json')==e['red_evidence_sha']
 e['owned_live_elfs']=[]
 binaries={str(b/'tests/lobby'/x) for x in e['registered']}|{str(redpath/'co-red')}
 for q in Path('/proc').iterdir():
  if not q.name.isdigit():continue
  try:
   if str((q/'exe').resolve()) in binaries:e['owned_live_elfs'].append(int(q.name))
  except OSError:pass
 e['fd_after']=fd();e['threads_after']=th()
 assert rc==0 and not failed and not skipped and e['artifacts_stable'] and e['source_stable'] and e['red_evidence_stable'] and e['pid_gone'] and e['group_gone'] and not e['owned_live_elfs'] and not e['forced'];assert e['fd_before']==e['fd_after'] and e['threads_before']==e['threads_after']
 e['state']='AUTHORITY61_COORDINATOR30_GREEN91'
except Exception as x:
 e.update(state='GREEN_FAILURE_NO_RETRY',error=repr(x));(out/'error.log').write_text(traceback.format_exc())
finally:
 save();print(json.dumps({'out':str(out),'state':e['state'],'junit':e.get('junit'),'properties':e.get('causal_green_properties'),'error':e.get('error'),'source_stable':e.get('source_stable'),'artifacts_stable':e.get('artifacts_stable')}),flush=True)
 if e['state']!='AUTHORITY61_COORDINATOR30_GREEN91':raise SystemExit(1)

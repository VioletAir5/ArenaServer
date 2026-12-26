from pathlib import Path
import json,hashlib,subprocess,datetime,time,os,signal,re,traceback,shutil,shlex
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness'); b=r/'build'; c=Path(__file__).resolve().parent
m=json.loads((r/'.cache/snapshot-reclamation/source-manifest.json').read_text()); sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
targets=['arena_lobby_authority_tests','arena_lobby_room_coordinator_tests','arena_room_worker_tests','arena_room_migration_tests','arena_lobby_replay_tests','arena_lobby_replay_store_tests','arena_room_archive_migration_tests','arena_lobby_archive_view_tests','arena_lobby_service_tests']
o=c/('business-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));o.mkdir();(c/'active-business.txt').write_text(str(o));e={'state':'PREFLIGHT','out':str(o),'targets':targets,'manifest':m,'forced':False,'steps':[]}; save=lambda:(o/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
fd=lambda:len(list(Path('/proc/self/fd').iterdir())); th=lambda:len(list(Path('/proc/self/task').iterdir()))
def sources():
 ps=subprocess.check_output(['git','ls-files','-z'],cwd=r).decode().split('\0');return {p:sha(r/p) for p in ps if p and (r/p).is_file()}
def live(name,args,timeout,env=None):
 st=time.monotonic()
 with (o/(name+'.log')).open('w') as log:
  p=subprocess.Popen(args,cwd=r,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);row={'name':name,'args':args,'pid':p.pid,'pgid':os.getpgid(p.pid)};e['steps'].append(row);e['state']=name+'_RUNNING';save();print(json.dumps({'stage':e['state'],'pid':p.pid,'out':str(o)}),flush=True)
  try:row['rc']=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   e['forced']=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   row['rc']=124
 row['seconds']=time.monotonic()-st;row['pid_gone']=not Path('/proc',str(p.pid)).exists()
 try:os.killpg(p.pid,0);row['group_gone']=False
 except ProcessLookupError:row['group_gone']=True
 save();print(json.dumps({'stage':name+'_TERMINAL',**row}),flush=True);return row
try:
 e['source_before']=sources();assert all(sha(r/p)==v for p,v in m['files'].items());e['head']=subprocess.check_output(['git','rev-parse','HEAD'],cwd=r,text=True).strip();e['fd_before']=fd();e['threads_before']=th();save()
 build=live('build',['cmake','--build',str(b),'--parallel','2','--target',*targets,'--verbose'],1800);assert build['rc']==0 and not e['forced'];assert sources()==e['source_before'];assert all(sha(r/p)==v for p,v in m['files'].items())
 inv=subprocess.check_output(['ctest','--test-dir',str(b),'--show-only=json-v1'],cwd=r,text=True);(o/'inventory.json').write_text(inv);selected=[t for t in json.loads(inv)['tests'] if t.get('command') and Path(t['command'][0]).name in targets];names=[t['name'] for t in selected];assert len(names)==len(set(names)) and not any(n.startswith('AtomicJournalTest.') for n in names)
 counts={x:sum(Path(t['command'][0]).name==x for t in selected) for x in targets};assert all(counts.values()),counts;assert not any(p['name']=='DISABLED' and p['value'] for t in selected for p in t.get('properties',[]));e['inventory_counts']=counts;e['selected']=names;e['disabled']=0;save();print(json.dumps({'stage':'INVENTORY','counts':counts,'total':len(names)}),flush=True)
 # Collect actual binary/archive link closure, actual object/dependency input closure, and ldd DSOs.
 binaries={Path(t['command'][0]).resolve() for t in selected};arts=set(binaries);objects=set();linkfiles=set();libs=set()
 for binary in binaries:
  lp=binary.parent/'CMakeFiles'/((binary.name)+'.dir')/'link.txt';assert lp.is_file(),lp;linkfiles.add(lp);av=shlex.split(lp.read_text())
  for a in av:
   q=(binary.parent/a).resolve() if not a.startswith('/') else Path(a).resolve()
   if q.is_file() and q.suffix in ('.a','.so'):libs.add(q)
   if q.is_file() and q.suffix=='.o':objects.add(q)
 for lib in libs:
  if lib.suffix=='.a' and lib.is_relative_to(b):
   tn=lib.name.removeprefix('lib').removesuffix('.a');lp=lib.parent/'CMakeFiles'/(tn+'.dir')/'link.txt'
   if lp.exists():
    linkfiles.add(lp)
    for a in shlex.split(lp.read_text()):
     q=(lib.parent/a).resolve() if not a.startswith('/') else Path(a).resolve()
     if q.is_file() and q.suffix=='.o':objects.add(q)
 inputs=set();deps=set()
 for obj in objects:
  d=Path(str(obj)+'.d');assert d.is_file(),d;deps.add(d);tokens=shlex.split(d.read_text().replace('\\\n',' '));tokens=tokens[1:]
  for t in tokens:
   q=Path(t) if t.startswith('/') else b/t
   if q.is_file():inputs.add(q.resolve())
 dsos=set()
 for binary in binaries:
  txt=subprocess.check_output(['ldd',str(binary)],text=True);(o/(binary.name+'.ldd')).write_text(txt)
  for token in txt.split():
   if token.startswith('/') and Path(token).is_file():dsos.add(Path(token).resolve())
 arts|=objects|deps|libs|linkfiles|dsos;header=r/'shared/include/persistence/AtomicJournal.h';assert header in inputs
 e['header_dependent_objects']=[str(obj) for obj in sorted(objects) if str(header) in Path(str(obj)+'.d').read_text()];e['closure_counts']={'binaries':len(binaries),'objects':len(objects),'deps':len(deps),'libs':len(libs),'dsos':len(dsos),'actual_input_files':len(inputs)}
 e['artifacts_before']={str(p):sha(p) for p in sorted(arts)};e['inputs_before']={str(p):sha(p) for p in sorted(inputs)}
 comp=[]
 for line in (o/'build.log').read_text().splitlines():
  if ' -c ' in line and ('g++' in line or 'c++' in line):comp.append(line)
 e['actual_compile_commands']=comp;save()
 raw=o/'raw-gtest';raw.mkdir();env=os.environ.copy();env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1';env['GTEST_OUTPUT']='xml:'+str(raw)+'/'
 test=live('ctest',['ctest','--test-dir',str(b),'--parallel','1','--verbose','--output-on-failure','--no-tests=error','--output-junit',str(o/'junit.xml'),'-R','^('+'|'.join(re.escape(n) for n in names)+')$'],900,env)
 import xml.etree.ElementTree as ET
 cases=ET.parse(o/'junit.xml').getroot().findall('.//testcase');assert len(cases)==len(names) and {t.attrib['name'] for t in cases}==set(names);failed=[t.attrib['name'] for t in cases if t.find('failure') is not None or t.find('error') is not None];skipped=[t.attrib['name'] for t in cases if t.find('skipped') is not None];e['junit']={'total':len(cases),'passed':len(cases)-len(failed)-len(skipped),'failed':failed,'skipped':skipped}
 last=b/'Testing/Temporary/LastTest.log'
 if last.exists():shutil.copyfile(last,o/'LastTest.log')
 rawcases=[]
 for p in raw.glob('*.xml'):rawcases.extend(ET.parse(p).getroot().findall('.//testcase'))
 e['raw_gtest_count']=len(rawcases);assert len(rawcases)==len(names) and {x.attrib['classname']+'.'+x.attrib['name'] for x in rawcases}==set(names)
 e['source_stable']=sources()==e['source_before'];e['artifacts_stable']=all(sha(p)==v for p,v in e['artifacts_before'].items());e['inputs_stable']=all(sha(p)==v for p,v in e['inputs_before'].items());e['manifest_stable']=all(sha(r/p)==v for p,v in m['files'].items());e['fd_after']=fd();e['threads_after']=th();e['owned_live_elfs']=[]
 for q in Path('/proc').iterdir():
  if q.name.isdigit():
   try:
    if (q/'exe').resolve() in binaries:e['owned_live_elfs'].append(int(q.name))
   except OSError:pass
 assert e['source_stable'] and e['artifacts_stable'] and e['inputs_stable'] and e['manifest_stable'];assert all(x['pid_gone'] and x['group_gone'] for x in e['steps']) and not e['owned_live_elfs'];assert e['fd_before']==e['fd_after'] and e['threads_before']==e['threads_after'];assert test['rc']==0 and not failed and not skipped and not e['forced'];e['state']='BUSINESS_GREEN'
except Exception as ex:
 e.update(state='FAILURE_PRESERVED_NO_RETRY',error=repr(ex));(o/'error.log').write_text(traceback.format_exc())
finally:
 save();print(json.dumps({'stage':e['state'],'out':str(o),'inventory':e.get('inventory_counts'),'junit':e.get('junit'),'error':e.get('error'),'forced':e['forced']}),flush=True)

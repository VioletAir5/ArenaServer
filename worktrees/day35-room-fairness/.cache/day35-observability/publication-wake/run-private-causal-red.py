from pathlib import Path
import json,hashlib,subprocess,os,signal,time,shlex,re,traceback
import xml.etree.ElementTree as ET
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=Path(__file__).resolve().parent;b=r/'build';out=Path((c/'active-validation.txt').read_text().strip());e=json.loads((out/'evidence.json').read_text());assert e['state']=='NORMAL_BUILT_GREEN_TESTS_NOT_RUN_READY_FOR_PRIVATE_RED'
m=json.loads((c/'source-manifest.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def groupgone(pid):
 try:os.killpg(pid,0);return False
 except ProcessLookupError:return True
def stable():
 assert all(sha(r/p)==v for p,v in e['source_before'].items())
 assert all(sha(r/p)==v for p,v in m['after'].items())
 assert sha(m['causal_red']['path'])==m['causal_red']['sha']
def run(label,args,cwd=r,expected=0,timeout=180,env=None):
 with (out/(label+'.log')).open('w') as f:
  p=subprocess.Popen(list(map(str,args)),cwd=cwd,env=env,stdout=f,stderr=subprocess.STDOUT,start_new_session=True);x={'label':label,'argv':list(map(str,args)),'cwd':str(cwd),'pid':p.pid};e['commands'].append(x);save();print(json.dumps({'stage':label,'pid':p.pid,'out':str(out)}),flush=True)
  try:x['rc']=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   e['forced']=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   x['rc']=124
 x['pid_gone']=not Path('/proc',str(p.pid)).exists();x['group_gone']=groupgone(p.pid);save();assert x['rc']==expected,(label,x['rc'],expected);return (out/(label+'.log')).read_text()
def closure():
 result={};deps={}
 for target in ['arena_lobby_authority_tests','arena_lobby_room_coordinator_tests']:
  binary=b/'tests/lobby'/target;link=binary.parent/'CMakeFiles'/f'{target}.dir/link.txt';paths=[binary,link]
  for arg in shlex.split(link.read_text()):
   if arg.endswith('.a') or '.so' in arg:
    p=Path(arg) if Path(arg).is_absolute() else (binary.parent/arg).resolve()
    if p.is_file():paths.append(p)
  ldd=subprocess.check_output(['ldd',str(binary)],text=True)
  for path in re.findall(r'(/[^\s()]+)',ldd):
   p=Path(path)
   if p.is_file():paths.append(p.resolve())
  result.update({str(p):sha(p) for p in paths})
 for row in e['actual_compilations']:
  for k in ['object','dep']:result[row[k]]=sha(row[k])
  deps.update({p:sha(p) for p in row['actual_deps']})
 return {'artifacts':result,'actual_inputs':deps}
try:
 stable();e['formal_green_before_red']=closure();e['state']='PRIVATE_RED_PREPARING';save()
 src=Path(m['causal_red']['path']);actual=(r/'services/lobby/src/RoomCoordinator.cpp').read_text();variant=src.read_text();removed='            watchPublications();\n';assert actual.count(removed)==1 and actual.replace(removed,'',1)==variant
 co=next(row for row in e['actual_compilations'] if row['source']==str(r/'services/lobby/src/RoomCoordinator.cpp'));args=co['argv'][:];obj=out/'RoomCoordinator.cpp.o';dep=out/'RoomCoordinator.cpp.o.d'
 assert args.count(co['source'])==1;args=[str(src) if a==co['source'] else a for a in args]
 for flag,value in [('-o',obj),('-MF',dep),('-MT',obj)]:args[args.index(flag)+1]=str(value)
 args+=['-I'+str(r/'services/lobby/src')];assert any('sanitize=undefined' in x for x in args)
 run('compile-red-co',args,Path(co['cwd']))
 dependencies={}
 for arg in shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1]):
  p=Path(arg) if Path(arg).is_absolute() else (Path(co['cwd'])/arg).resolve()
  if p.is_file():dependencies[str(p.resolve())]=sha(p)
 assert dependencies[str(r/'services/lobby/include/lobby/LobbyAuthority.h')]==m['after']['services/lobby/include/lobby/LobbyAuthority.h']
 assert str(r/'services/lobby/src/RoomJobIndex.h') in dependencies
 archive=out/'libarena_lobby_room_coordinator.red.a';run('archive-red-co',['ar','rcs',str(archive),str(obj)])
 assert subprocess.check_output(['ar','t',str(archive)],text=True).splitlines()==['RoomCoordinator.cpp.o']
 binary=b/'tests/lobby/arena_lobby_room_coordinator_tests';linkfile=binary.parent/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt';link=shlex.split(linkfile.read_text());formalarg=next(x for x in link if Path(x).name=='libarena_lobby_room_coordinator.a');assert link.count(formalarg)==1
 elf=out/'co-red';link=[str(archive) if a==formalarg else a for a in link];link[link.index('-o')+1]=str(elf);link+=['-Wl,-Map='+str(out/'red.map')];run('link-red-co',link,binary.parent)
 maptext=(out/'red.map').read_text();assert 'libarena_lobby_room_coordinator.red.a(RoomCoordinator.cpp.o)' in maptext;assert 'libarena_lobby_room_coordinator.a(' not in maptext
 e['private_red_compilation']={'source':str(src),'source_sha':sha(src),'argv':args,'object':str(obj),'object_sha':sha(obj),'dependency':str(dep),'dependency_sha':sha(dep),'dependencies':dependencies,'archive':str(archive),'archive_sha':sha(archive),'link_argv':link,'elf':str(elf),'elf_sha':sha(elf)}
 stable();assert closure()==e['formal_green_before_red'];e['private_before_test']={str(p):sha(p) for p in [obj,dep,archive,elf,out/'red.map']};e['state']='PRIVATE_CAUSAL_RED_RUNNING';save()
 case=m['causal_red']['test'];d=out/'private-ctest';d.mkdir();raw=out/'red-gtest.xml';junit=out/'red-junit.xml'
 (d/'CTestTestfile.cmake').write_text(f'add_test("{case}" "{elf}" "--gtest_filter={case}" "--gtest_output=xml:{raw}")\nset_tests_properties("{case}" PROPERTIES WORKING_DIRECTORY "{binary.parent}" TIMEOUT 30)\n')
 env=os.environ.copy();env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1';e['UBSAN_OPTIONS']=env['UBSAN_OPTIONS'];start=time.monotonic()
 run('private-ctest-red',['ctest','--test-dir',str(d),'--parallel','1','--output-on-failure','--no-tests=error','--output-junit',str(junit)],expected=8,timeout=60,env=env)
 e['red_seconds']=time.monotonic()-start
 cases=ET.parse(raw).getroot().findall('.//testcase');assert len(cases)==1;tc=cases[0];assert tc.attrib.get('classname')+'.'+tc.attrib.get('name')==case
 assert tc.attrib.get('status')=='run' and tc.attrib.get('result')=='completed' and tc.find('skipped') is None and tc.find('error') is None
 properties={x.attrib['name']:x.attrib['value'] for x in tc.findall('./properties/property')};required=['coordinator_constructor_before_ns','first_poll_earliest_due_ns','tick_observed_ns','actual_applied_before_poll'];assert set(required)<=set(properties),properties
 ctor=int(properties['coordinator_constructor_before_ns']);earliest=int(properties['first_poll_earliest_due_ns']);observed=int(properties['tick_observed_ns']);assert earliest-ctor==100000000 and observed>=earliest;assert properties['actual_applied_before_poll'] in ['0','false']
 failures=[x.text or x.attrib.get('message','') for x in tc.findall('failure')];assert len(failures)==2,failures
 assert any('Value of: applied' in x for x in failures) and any('observed' in x and 'earliestPoll' in x for x in failures),failures
 jcases=ET.parse(junit).getroot().findall('.//testcase');assert len(jcases)==1 and jcases[0].attrib['name']==case and jcases[0].find('failure') is not None and jcases[0].find('skipped') is None
 e['red_junit']={'total':1,'failed':[case],'skipped':[],'failure_count':len(failures),'properties':properties,'failure_text':failures,'classification':'GENUINE_CAUSAL_RED: fixture qualification passed; no publication subscription, no cutoff before earliest possible original poll. Exact two behavior assertions failed; no setup/compile/timeout/crash.'}
 e['formal_green_after_red']=closure();e['formal_green_stable']=e['formal_green_before_red']==e['formal_green_after_red'];e['private_after_test']={p:sha(p) for p in e['private_before_test']};e['private_stable']=e['private_after_test']==e['private_before_test'];stable();e['source_stable']=True
 e['live_owned_elfs']=[]
 for q in Path('/proc').iterdir():
  if not q.name.isdigit():continue
  try:
   if str((q/'exe').resolve()) in [str(elf),str(binary),str(b/'tests/lobby/arena_lobby_authority_tests')]:e['live_owned_elfs'].append(int(q.name))
  except OSError:pass
 assert e['formal_green_stable'] and e['private_stable'] and not e['live_owned_elfs'] and not e['forced'];assert all(x['pid_gone'] and x['group_gone'] for x in e['commands'])
 e['state']='CAUSAL_PRIVATE_RED_CONFIRMED_FORMAL_GREEN_NOT_RUN'
except Exception as x:
 e.update(state='RED_UNEXPECTED_OR_TOOL_SETUP_FAILURE_NO_RETRY',error=repr(x));(out/'red-error.log').write_text(traceback.format_exc())
finally:
 save();print(json.dumps({'out':str(out),'state':e['state'],'error':e.get('error'),'red_junit':e.get('red_junit'),'green_tests_run':False}),flush=True)
 if e['state']!='CAUSAL_PRIVATE_RED_CONFIRMED_FORMAL_GREEN_NOT_RUN':raise SystemExit(1)

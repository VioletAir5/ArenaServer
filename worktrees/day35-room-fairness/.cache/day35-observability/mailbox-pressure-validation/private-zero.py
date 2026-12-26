from pathlib import Path
import json,hashlib,subprocess,shlex,re,os,time,signal,traceback,shutil,xml.etree.ElementTree as ET
R=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');B=R/'build';C=Path(__file__).resolve().parent;O=Path((C/'active.txt').read_text());E=json.loads((O/'evidence.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();save=lambda:(O/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
NAMES=['RoomWorker.MailboxPressureSeparatesRoomsAndIncarnations','RoomWorker.CancelledMailboxPressureStaysUntilPhysicalCpuCompletion']
def stable():
 assert all(sha(R/p)==v for p,v in E['source_before'].items())
 for key in ['formal_before','inputs_before']:
  if key in E:assert all(sha(p)==v for p,v in E[key].items()),key
def run(name,args,cwd=R,expected=0,env=None):
 with (O/(name+'.log')).open('w') as f:
  p=subprocess.Popen(list(map(str,args)),cwd=cwd,env=env,stdout=f,stderr=subprocess.STDOUT,start_new_session=True);row={'name':name,'argv':list(map(str,args)),'cwd':str(cwd),'pid':p.pid,'pgid':os.getpgid(p.pid)};E.setdefault('private_commands',[]).append(row);save();print(json.dumps({'stage':name,'pid':p.pid,'out':str(O)}),flush=True)
  try:row['rc']=p.wait(timeout=120)
  except subprocess.TimeoutExpired:
   E['forced']=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   row['rc']=124
 row['pid_gone']=not Path('/proc',str(p.pid)).exists()
 try:os.killpg(p.pid,0);row['group_gone']=False
 except ProcessLookupError:row['group_gone']=True
 save();assert row['rc']==expected,(name,row['rc'],expected);return (O/(name+'.log')).read_text()
def closure(binaries):
 arts=set(binaries);objects=set();libs=set();links=set()
 for binary in binaries:
  lp=binary.parent/'CMakeFiles'/(binary.name+'.dir')/'link.txt';links.add(lp)
  for a in shlex.split(lp.read_text()):
   q=(binary.parent/a).resolve()
   if q.is_file() and q.suffix in ('.a','.so'):libs.add(q)
   if q.is_file() and q.suffix=='.o':objects.add(q)
 for lib in libs:
  lp=lib.parent/'CMakeFiles'/(lib.name.removeprefix('lib').removesuffix('.a')+'.dir')/'link.txt'
  if lib.suffix=='.a' and lib.is_relative_to(B) and lp.exists():
   links.add(lp)
   for a in shlex.split(lp.read_text()):
    q=(lib.parent/a).resolve()
    if q.is_file() and q.suffix=='.o':objects.add(q)
 inputs=set();deps=set();dsos=set()
 for obj in objects:
  d=Path(str(obj)+'.d');assert d.exists();deps.add(d)
  for a in shlex.split(d.read_text().replace('\\\n',' ').split(':',1)[1]):
   q=Path(a) if a.startswith('/') else B/a
   if q.is_file():inputs.add(q.resolve())
 for binary in binaries:
  for a in subprocess.check_output(['ldd',str(binary)],text=True).split():
   if a.startswith('/') and Path(a).is_file():dsos.add(Path(a).resolve())
 arts|=objects|libs|links|deps|dsos
 return {str(p):sha(p) for p in sorted(arts)},{str(p):sha(p) for p in sorted(inputs)},{'binaries':len(binaries),'objects':len(objects),'deps':len(deps),'libs':len(libs),'DSOs':len(dsos),'input_files':len(inputs)}
try:
 assert E['state']=='NORMAL_BUILT_NO_GREEN' and E['build_rc']==0;stable();E['fd_before_private']=len(list(Path('/proc/self/fd').iterdir()));E['threads_before_private']=len(list(Path('/proc/self/task').iterdir()))
 inv=subprocess.check_output(['ctest','--test-dir',str(B),'--show-only=json-v1'],cwd=R,text=True);(O/'inventory.json').write_text(inv);testdata=json.loads(inv)['tests'];selected=[t for t in testdata if t.get('command') and Path(t['command'][0]).name in ['arena_room_worker_tests','arena_lobby_room_coordinator_tests']];counts={target:sum(Path(t['command'][0]).name==target for t in selected) for target in ['arena_room_worker_tests','arena_lobby_room_coordinator_tests']};assert counts=={'arena_room_worker_tests':30,'arena_lobby_room_coordinator_tests':32};assert len({t['name'] for t in selected})==62 and set(NAMES)<={t['name'] for t in selected};assert not any(p['name']=='DISABLED' and p['value'] for t in selected for p in t.get('properties',[]));E['formal_registered']=[t['name'] for t in selected];E['inventory_counts']=counts;E['disabled']=0
 binaries={Path(t['command'][0]) for t in selected};E['formal_before'],E['inputs_before'],E['closure']=closure(binaries);header=R/'services/room/worker/include/room/RoomWorker.h';assert str(header) in E['inputs_before']
 fresh=[x for x in (O/'normal-build.log').read_text().splitlines() if ' -c ' in x and '/usr/bin/g++-15' in x];E['normal_actual_compile_commands']=fresh
 for source in ['services/room/worker/src/RoomWorker.cpp','tests/room/RoomWorkerTest.cpp','tests/lobby/RoomCoordinatorTest.cpp']:
  assert any(x.rstrip().endswith(' -c '+str(R/source)) for x in fresh),source
 source=R/'services/room/worker/src/RoomWorker.cpp';text=source.read_text();needle='        return {\n            found->second.jobs,\n            found->second.operations,\n            found->second.bytes};';assert text.count(needle)==1;variant=O/'RoomWorker.zeroGetter.cpp';variant.write_text(text.replace(needle,'        return {};'));E['reference_mutation']='Only known-row observeMailbox aggregate return becomes {}; all global qualification, actual queue/CPU behavior unchanged.'
 entry=next(t for t in json.loads((B/'compile_commands.json').read_text()) if Path(t['file'])==source);argv=shlex.split(entry['command']);obj=O/'RoomWorker.cpp.o';dep=O/'RoomWorker.cpp.o.d';argv[argv.index('-c')+1]=str(variant);argv[argv.index('-o')+1]=str(obj);argv+=['-MD','-MF',str(dep)];assert '-fsanitize=undefined' in argv and '-std=gnu++23' in argv;run('private-compile',argv,Path(entry['directory']));assert str(header) in dep.read_text();E['private_variant_sha']=sha(variant);E['private_object_sha']=sha(obj);E['private_dep_sha']=sha(dep)
 formal=B/'services/room/worker/libarena_room_worker.a';private=O/'libarena_room_worker.zero.a';members=subprocess.check_output(['ar','t',str(formal)],text=True).splitlines();assert members.count('RoomWorker.cpp.o')==1;payloads={n:hashlib.sha256(subprocess.check_output(['ar','p',str(formal),n])).hexdigest() for n in members};shutil.copyfile(formal,private);run('private-ar',['ar','r',str(private),str(obj)]);run('private-ranlib',['ranlib',str(private)]);assert subprocess.check_output(['ar','t',str(private)],text=True).splitlines()==members
 after={n:hashlib.sha256(subprocess.check_output(['ar','p',str(private),n])).hexdigest() for n in members};assert after['RoomWorker.cpp.o']==sha(obj);assert all(after[n]==v for n,v in payloads.items() if n!='RoomWorker.cpp.o');E['archive_members']=members;E['all_unmodified_member_payloads_exact']=True
 binary=B/'tests/room/arena_room_worker_tests';lp=binary.parent/'CMakeFiles/arena_room_worker_tests.dir/link.txt';link=shlex.split(lp.read_text());indices=[i for i,x in enumerate(link) if (binary.parent/x).resolve()==formal];assert len(indices)==1;link[indices[0]]=str(private);red=O/'worker-zero';link[link.index('-o')+1]=str(red);link+=['-Wl,-Map='+str(O/'worker-zero.map')];run('private-link',link,binary.parent);assert str(private)+'(RoomWorker.cpp.o)' in (O/'worker-zero.map').read_text();assert not any(str(formal)+'('+n+')' in (O/'worker-zero.map').read_text() for n in members)
 d=O/'private-ctest';d.mkdir();lines=[]
 for name in NAMES:
  lines+=['add_test([=['+name+']=] [=['+str(red)+']=] [=[--gtest_filter='+name+']=] [=[--gtest_output=xml:'+str(O/(name+'.xml'))+']=])','set_tests_properties([=['+name+']=] PROPERTIES TIMEOUT 20)']
 (d/'CTestTestfile.cmake').write_text('\n'.join(lines)+'\n');env=os.environ.copy();env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1';run('private-zero-test',['ctest','--test-dir',str(d),'--parallel','1','--verbose','--output-on-failure','--no-tests=error','--output-junit',str(O/'red-junit.xml')],expected=8,env=env)
 cases=ET.parse(O/'red-junit.xml').getroot().findall('.//testcase');assert len(cases)==2 and {x.attrib['name'] for x in cases}==set(NAMES) and all(x.find('failure') is not None and x.find('skipped') is None for x in cases);props={}
 for name in NAMES:
  raw=ET.parse(O/(name+'.xml')).getroot().findall('.//testcase');assert len(raw)==1;case=raw[0];assert case.attrib.get('result')=='completed';properties={x.attrib['name']:x.attrib['value'] for x in case.findall('.//property')};props[name]=properties;assert properties['global_hot_jobs']=='2' and properties['reported_hot_jobs']=='0';failures=case.findall('failure');assert failures and all(any(x in f.attrib.get('message','')+str(f.text) for x in ['hotPressure','nextPressure','beforeCancel','retained.','mailboxPressure(']) for f in failures)
  if name==NAMES[0]:assert properties['global_jobs_after_new_incarnation']=='3' and properties['reported_new_incarnation_jobs']=='0'
  else:assert properties['global_jobs_after_stop']=='1' and properties['reported_jobs_after_stop']=='0'
 E['causal_properties']=props;E['private_red_two_behavior_cases']=True;stable();E['formal_and_inputs_stable']=True;E['fd_after_private']=len(list(Path('/proc/self/fd').iterdir()));E['threads_after_private']=len(list(Path('/proc/self/task').iterdir()));assert E['fd_before_private']==E['fd_after_private'] and E['threads_before_private']==E['threads_after_private'];assert all(x['pid_gone'] and x['group_gone'] for x in E['private_commands']) and not E['forced'];E['state']='CAUSAL_ZERO_GETTER_RED_CONFIRMED_FORMAL62_NOT_RUN'
except Exception as ex:E.update(state='TOOL_OR_BEHAVIOR_FAILURE_PRESERVED_NO_RETRY',error=repr(ex));(O/'private-error.log').write_text(traceback.format_exc())
finally:save();print(json.dumps({'state':E['state'],'out':str(O),'error':E.get('error'),'counts':E.get('inventory_counts'),'properties':E.get('causal_properties')}),flush=True)

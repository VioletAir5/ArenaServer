from pathlib import Path
import argparse,datetime,hashlib,json,os,re,shlex,signal,subprocess,time,traceback
import xml.etree.ElementTree as ET
c=Path(__file__).resolve().parent;plan=json.loads((c/'plan.json').read_text());r=Path(plan['root']);b=r/'build';sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
ap=argparse.ArgumentParser();ap.add_argument('--execute',action='store_true');ap.add_argument('--parent-evidence',default=plan['parent_evidence']);args=ap.parse_args()
if not args.execute:
 print(json.dumps({'state':'PREPARED_ONLY_NO_NATIVE_EXECUTION','plan_sha':sha(c/'plan.json'),'command':['python3',str(Path(__file__).resolve()),'--execute','--parent-evidence',args.parent_evidence]}));raise SystemExit(0)
out=c/('validation-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));out.mkdir();e={'state':'PREFLIGHT','out':str(out),'commands':[],'forced':False,'scope':plan['scope']};save=lambda:(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def gone(pid):
 try:os.killpg(pid,0);return False
 except ProcessLookupError:return True
def run(label,av,cwd=r,expected=0,timeout=300,env=None):
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(list(map(str,av)),cwd=cwd,stdout=log,stderr=subprocess.STDOUT,env=env,start_new_session=True);row={'label':label,'argv':list(map(str,av)),'cwd':str(cwd),'pid':p.pid,'started_mono':time.monotonic()};e['commands'].append(row);e['state']=label+'_RUNNING';save();print(json.dumps({'stage':e['state'],'pid':p.pid,'out':str(out)}),flush=True)
  try:row['rc']=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   e['forced']=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   row['rc']=124
 row.update(seconds=time.monotonic()-row['started_mono'],pid_gone=not Path('/proc',str(p.pid)).exists(),group_gone=gone(p.pid));save();assert row['rc']==expected,(label,row['rc'],expected);return (out/(label+'.log')).read_text()
def snapshots(paths):return {str(Path(p)):sha(p) for p in sorted(set(map(str,paths)))}
def verify(values):assert all(Path(p).is_file() and sha(p)==v for p,v in values.items()),'SHA drift/missing file'
def deps(path,cwd):
 result={}
 for token in shlex.split(path.read_text().replace('\\\n',' ').split(':',1)[1]):
  p=Path(token);p=p if p.is_absolute() else (cwd/p).resolve();assert p.is_file(),p;result[str(p.resolve())]=sha(p)
 return result
def actual_command(parent,source):
 found=[]
 for line in parent['actual_compile_commands']:
  words=shlex.split(line)
  if '-c' not in words or str(source) not in words:continue
  cwd=r
  if '&&' in words:
   split=words.index('&&');assert words[0]=='cd' and split==2,words;cwd=Path(words[1]);words=words[split+1:]
  assert Path(words[0]).name in ['g++-15','c++','g++'];assert words.count(str(source))==1;found.append((cwd,words,line))
 assert len(found)==1,(source,len(found));return found[0]
try:
 parent_path=Path(args.parent_evidence).resolve();parent=json.loads(parent_path.read_text());assert parent['state']==plan['required_parent_state'];assert parent['junit']=={'total':98,'passed':98,'failed':[],'skipped':[]};assert parent['source_stable'] and parent['artifacts_stable'] and parent['inputs_stable'] and parent['manifest_stable'] and not parent['forced']
 e['parent']={'path':str(parent_path),'sha':sha(parent_path),'state':parent['state'],'actual_compile_commands':parent['actual_compile_commands']};e['source_before']=parent['source_before'];verify({str(r/p):v for p,v in e['source_before'].items()});verify(parent['artifacts_before']);verify(parent['inputs_before']);verify({str(r/p):v for p,v in plan['source_guards'].items()});verify({str(c/p):v for p,v in plan['candidates'].items()})
 e['formal_before']={**parent['artifacts_before'],**parent['inputs_before']};e['fd_before']=len(list(Path('/proc/self/fd').iterdir()));e['threads_before']=len(list(Path('/proc/self/task').iterdir()));e['actual_compilations']=[];save()
 co=r/'services/lobby/src/RoomCoordinator.cpp';test=r/'tests/lobby/RoomCoordinatorTest.cpp';enabled=(c/'RoomCoordinator.enabled.cpp').read_text();reference=(c/'RoomCoordinator.reference.cpp').read_text();assert enabled.replace('const bool reusable = cached &&','const bool reusable = false && cached &&',1)==reference
 objects={}
 for label,source,variant in [('observed-test',test,c/'RoomCoordinatorTest.observed.cpp'),('reference-co',co,c/'RoomCoordinator.reference.cpp'),('enabled-co',co,c/'RoomCoordinator.enabled.cpp')]:
  cwd,av,proof=actual_command(parent,source);original=av[:];obj=out/(label+'.o');dep=out/(label+'.o.d');av=[str(variant) if x==str(source) else x for x in av];av[av.index('-o')+1]=str(obj)
  for flag,value in [('-MF',dep),('-MT',obj)]:
   if flag in av:av[av.index(flag)+1]=str(value)
   else:av.extend([flag,str(value)])
  if '-MD' not in av and '-MMD' not in av:av.append('-MD')
  av+=['-I'+str(r/'services/lobby/src'),'-iquote',str(r/'tests/lobby')];assert '-g' in av and '-fsanitize=undefined' in av;assert not any('sanitize=address' in x or 'sanitize=thread' in x for x in av)
  run('compile-'+label,av,cwd);d=deps(dep,cwd);header=r/'services/lobby/include/lobby/RoomDirectory.h';assert d[str(header)]==parent['manifest']['files']['services/lobby/include/lobby/RoomDirectory.h'];assert str(r/'services/lobby/src/RoomJobIndex.h') in d;assert d[str(variant)]==plan['candidates'][variant.name]
  e['actual_compilations'].append({'source':str(variant),'source_sha':sha(variant),'original_source':str(source),'actual_parent_command':proof,'argv':av,'cwd':str(cwd),'object':str(obj),'object_sha':sha(obj),'dep':str(dep),'dep_sha':sha(dep),'actual_dependencies':d});objects[label]=obj;save()
 formal=b/'tests/lobby/arena_lobby_room_coordinator_tests';linkfile=formal.parent/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt';link=shlex.split(linkfile.read_text());testarg=next(x for x in link if x.endswith('RoomCoordinatorTest.cpp.o'));coarg=next(x for x in link if Path(x).name=='libarena_lobby_room_coordinator.a');assert link.count(testarg)==link.count(coarg)==1
 elves={};e['links']=[]
 for kind in ['reference','enabled']:
  elf=out/('co-'+kind);mapfile=out/(kind+'.map');av=[str(objects['observed-test']) if x==testarg else str(objects[kind+'-co']) if x==coarg else x for x in link];av[av.index('-o')+1]=str(elf);av.append('-Wl,-Map='+str(mapfile));run('link-'+kind,av,formal.parent);mt=mapfile.read_text();assert str(objects[kind+'-co']) in mt and str(objects['observed-test']) in mt;assert 'libarena_lobby_room_coordinator.a(' not in mt
  ldd=subprocess.check_output(['ldd',str(elf)],text=True);(out/(kind+'.ldd')).write_text(ldd);assert 'not found' not in ldd;dsos={str(Path(x).resolve()):sha(Path(x).resolve()) for x in re.findall(r'(/[^\s()]+)',ldd) if Path(x).is_file()};assert dsos
  e['links'].append({'kind':kind,'argv':av,'link_source':str(linkfile),'elf':str(elf),'elf_sha':sha(elf),'map':str(mapfile),'map_sha':sha(mapfile),'dsos':dsos});elves[kind]=elf;save()
 private_paths=[*objects.values(),*(Path(row['dep']) for row in e['actual_compilations']),*elves.values(),*(out/(kind+'.map') for kind in elves)];e['private_before']=snapshots(private_paths);e['private_dependencies']={p:v for row in e['actual_compilations'] for p,v in row['actual_dependencies'].items()};e['results']={};verify(e['formal_before']);verify(e['private_dependencies']);save()
 env=os.environ.copy();env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1';e['UBSAN_OPTIONS']=env['UBSAN_OPTIONS']
 for kind,expected in [('reference',1),('enabled',0)]:
  raw=out/(kind+'.xml');log=run('test-'+kind,[elves[kind],'--gtest_filter='+plan['case'],'--gtest_output=xml:'+str(raw)],formal.parent,expected=expected,timeout=30,env=env);assert 'runtime error:' not in log and 'UndefinedBehaviorSanitizer' not in log
  cases=ET.parse(raw).getroot().findall('.//testcase');assert len(cases)==1;tc=cases[0];assert tc.attrib['classname']+'.'+tc.attrib['name']==plan['case'];assert tc.attrib.get('status')=='run' and tc.attrib.get('result')=='completed' and tc.find('error') is None and tc.find('skipped') is None
  props={x.attrib['name']:x.attrib['value'] for x in tc.findall('./properties/property')};assert set(['day35_receipt_probe_room','day35_receipt_probe_incarnation','day35_receipt_probe_visits','day35_receipt_probe_reuses'])<=set(props);visits=int(props['day35_receipt_probe_visits']);reuses=int(props['day35_receipt_probe_reuses']);assert int(props['day35_receipt_probe_room'])>0 and int(props['day35_receipt_probe_incarnation'])>0
  failures=[x.text or x.attrib.get('message','') for x in tc.findall('failure')]
  if kind=='reference':assert reuses==0 and visits>0 and len(failures)==2 and any('probeVisits' in x for x in failures) and any('probeReuses' in x for x in failures),failures
  else:assert reuses>0 and visits==0 and not failures,failures
  e['results'][kind]={'cases_run':1,'cases_passed':0 if failures else 1,'failure_count':len(failures),'failures':failures,'properties':props,'log_sha':sha(out/('test-'+kind+'.log')),'raw_xml_sha':sha(raw)};save()
 verify(e['formal_before']);verify(e['private_before']);verify(e['private_dependencies']);verify({str(r/p):v for p,v in e['source_before'].items()});verify({str(c/p):v for p,v in plan['candidates'].items()});e['source_stable']=e['formal_artifacts_stable']=e['private_artifacts_stable']=True
 e['fd_after']=len(list(Path('/proc/self/fd').iterdir()));e['threads_after']=len(list(Path('/proc/self/task').iterdir()));assert e['fd_before']==e['fd_after'] and e['threads_before']==e['threads_after'];e['live_owned_elfs']=[]
 for q in Path('/proc').iterdir():
  if q.name.isdigit():
   try:
    if (q/'exe').resolve() in set(elves.values()):e['live_owned_elfs'].append(int(q.name))
   except OSError:pass
 assert not e['live_owned_elfs'] and not e['forced'] and all(x['pid_gone'] and x['group_gone'] for x in e['commands']);e['state']='REFERENCE_TWO_CAUSAL_FAILS_ENABLED_PASS_NO_FORMAL_ARTIFACT_WRITES'
except Exception as ex:
 e.update(state='TOOL_SETUP_OR_UNEXPECTED_ASSERTION_NO_RETRY',error=repr(ex));(out/'error.log').write_text(traceback.format_exc())
finally:
 save();print(json.dumps({'state':e['state'],'out':str(out),'results':e.get('results'),'error':e.get('error'),'forced':e['forced']}),flush=True)
 if e['state']!='REFERENCE_TWO_CAUSAL_FAILS_ENABLED_PASS_NO_FORMAL_ARTIFACT_WRITES':raise SystemExit(1)
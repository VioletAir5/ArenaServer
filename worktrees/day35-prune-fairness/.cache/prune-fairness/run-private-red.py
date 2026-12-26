from pathlib import Path
import csv,datetime,hashlib,json,os,re,shlex,signal,subprocess,time,traceback
import xml.etree.ElementTree as ET
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');isolated=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-prune-fairness');c=isolated/'.cache/prune-fairness';b=r/'build';sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();m=json.loads((c/'source-manifest.json').read_text());parent_path=r/'.cache/day35-observability/mailbox-pressure-validation/build-red-20261105-232332/evidence.json';audit_path=r/'.cache/day35-observability/mailbox-pressure-validation/green62-20261105-232843/derived-audit.json';pa=json.loads(parent_path.read_text());audit=json.loads(audit_path.read_text());out=c/('red-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));out.mkdir();e={'state':'PREFLIGHT','out':str(out),'forced':False,'commands':[],'parent_evidence':str(parent_path),'parent_evidence_sha':sha(parent_path),'parent_derived_audit':str(audit_path),'parent_derived_audit_sha':sha(audit_path),'isolated_source_manifest_sha':sha(c/'source-manifest.json')};save=lambda:(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def verify(values):
 for p,v in values.items():assert Path(p).is_file() and sha(p)==v,p

def gone(pgid):
 try:os.killpg(pgid,0);return False
 except ProcessLookupError:return True

def run(label,av,cwd=r,expected=0,timeout=180,env=None):
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(list(map(str,av)),cwd=cwd,stdout=log,stderr=subprocess.STDOUT,env=env,start_new_session=True);row={'label':label,'argv':list(map(str,av)),'cwd':str(cwd),'pid':p.pid};e['commands'].append(row);e['state']=label+'_RUNNING';save();print(json.dumps({'stage':e['state'],'pid':p.pid,'out':str(out)}),flush=True)
  try:row['rc']=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   e['forced']=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   row['rc']=124
 row['pid_gone']=not Path('/proc',str(p.pid)).exists();row['group_gone']=gone(p.pid);save();assert row['rc']==expected,(label,row['rc'],expected);return (out/(label+'.log')).read_text()

def stable():
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=r,text=True).strip()==m['base'];assert not subprocess.check_output(['git','status','--porcelain'],cwd=r,text=True).strip();verify({str(r/p):v for p,v in pa['source_before'].items()});verify(pa['formal_before']);verify(pa['inputs_before']);verify({str(isolated/p):v for p,v in m['after'].items()});assert sha(parent_path)==e['parent_evidence_sha'] and sha(audit_path)==e['parent_derived_audit_sha'];assert sha(c/'source-manifest.json')==e['isolated_source_manifest_sha']
try:
 assert audit['state']=='DERIVED_SAME_CTEST_WORKER30_CO32_62_GREEN' and audit['cases']=={'total':62,'passed':62,'failed':[],'skipped':[]};assert audit['source_formal_inputs_RED_stable'] and not audit['forced'];assert pa['closure']=={'binaries':2,'objects':49,'deps':49,'libs':19,'DSOs':11,'input_files':2109};stable();e['inherited_scope']='Parent head label f0ba+exact3thenWIP bytes; actual current f848 source SHA matches all692. Inherit closed49TU/19libs/11DSOs and actual dependencies; do not call wholeclosure fresh.';e['fd_before']=len(list(Path('/proc/self/fd').iterdir()));e['threads_before']=len(list(Path('/proc/self/task').iterdir()));save()
 source=r/'tests/lobby/RoomCoordinatorTest.cpp';actual=[line for line in pa['normal_actual_compile_commands'] if ' -c '+str(source) in line];assert len(actual)==1;words=shlex.split(actual[0]);assert words[:1]==['cd'] and words[2]=='&&';cwd=Path(words[1]);av=words[3:];assert '-c' in av and '-fsanitize=undefined' in av and '-g' in av;obj=out/'RoomCoordinatorTest.cpp.o';dep=out/'RoomCoordinatorTest.cpp.o.d';av=[str(isolated/'tests/lobby/RoomCoordinatorTest.cpp') if x==str(source) else x for x in av]
 for flag,value in [('-o',obj),('-MF',dep),('-MT',obj)]:av[av.index(flag)+1]=str(value)
 run('compile-private-test',av,cwd);deps={};isolated_aliases=[]
 for token in shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1]):
  p=Path(token);p=p if p.is_absolute() else (cwd/p).resolve();assert p.is_file();deps[str(p.resolve())]=sha(p)
  if p.is_relative_to(isolated) and p!=isolated/'tests/lobby/RoomCoordinatorTest.cpp':
   primary=r/p.relative_to(isolated);assert sha(p)==sha(primary);isolated_aliases.append({'path':str(p),'same_byte_primary':str(primary),'sha':sha(p)})
 assert deps[str(isolated/'tests/lobby/RoomCoordinatorTest.cpp')]==m['after']['tests/lobby/RoomCoordinatorTest.cpp'];assert str(isolated/'services/lobby/src/RoomJobIndex.h') in deps;assert deps[str(r/'services/room/worker/include/room/RoomWorker.h')]==audit['frozen3']['services/room/worker/include/room/RoomWorker.h'];e['fresh_compilation']={'actual_parent_verbose_command':actual[0],'argv':av,'cwd':str(cwd),'source_sha':m['after']['tests/lobby/RoomCoordinatorTest.cpp'],'object':str(obj),'object_sha':sha(obj),'dep':str(dep),'dep_sha':sha(dep),'actual_dependencies':deps,'isolated_unmodified_header_aliases':isolated_aliases};save()
 formal=b/'tests/lobby/arena_lobby_room_coordinator_tests';linkfile=formal.parent/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt';link=shlex.split(linkfile.read_text());testarg=next(x for x in link if x.endswith('RoomCoordinatorTest.cpp.o'));coarg=next(x for x in link if Path(x).name=='libarena_lobby_room_coordinator.a');coarchive=(formal.parent/coarg).resolve();assert pa['formal_before'][str(coarchive)]==sha(coarchive);elf=out/'co-primary-reference';mp=out/'reference.map';link=[str(obj) if x==testarg else x for x in link];link[link.index('-o')+1]=str(elf);link+=['-Wl,-Map='+str(mp)];assert not any('--allow-multiple' in x for x in link);run('link-private-reference',link,formal.parent);maptext=mp.read_text();assert Path(coarg).name+'(RoomCoordinator.cpp.o)' in maptext;ldd=subprocess.check_output(['ldd',str(elf)],text=True);(out/'reference.ldd').write_text(ldd);assert 'not found' not in ldd;dsos={str(Path(x).resolve()):sha(Path(x).resolve()) for x in re.findall(r'(/[^\s()]+)',ldd) if Path(x).is_file()};assert len(dsos)==11;e['link']={'argv':link,'elf':str(elf),'elf_sha':sha(elf),'map_sha':sha(mp),'actual_primary_Co_archive':str(coarchive),'primary_Co_archive_sha':sha(coarchive),'DSOs':dsos};e['private_before']={str(p):sha(p) for p in [obj,dep,elf,mp]};stable();verify(deps);save();env=os.environ.copy();env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1';e['UBSAN_OPTIONS']=env['UBSAN_OPTIONS'];e['results']={}
 for label,case,expected in [('causal-red',m['new_case'],1),('updated-mixed','RoomCoordinator.ReceiptMemoRechecksMixedExpiryAndRollbackBeforeData',0)]:
  raw=out/(label+'.xml');text=run(label,[elf,'--gtest_filter='+case,'--gtest_output=xml:'+str(raw)],formal.parent,expected=expected,timeout=30,env=env);assert 'runtime error:' not in text and 'UndefinedBehaviorSanitizer' not in text;cases=ET.parse(raw).getroot().findall('.//testcase');assert len(cases)==1;tc=cases[0];assert tc.attrib['classname']+'.'+tc.attrib['name']==case and tc.attrib.get('status')=='run' and tc.attrib.get('result')=='completed' and tc.find('skipped') is None and tc.find('error') is None;failures=[x.text or x.attrib.get('message','') for x in tc.findall('failure')];props={x.attrib['name']:x.attrib['value'] for x in tc.findall('./properties/property')}
  if label=='causal-red':assert len(failures)==2 and any('Value of: applied' in x for x in failures) and any('progressed.receipts.at(pending).applied' in x for x in failures),failures;assert props['data_applied_while_control_held']=='0' and int(props['data_progress_nanos'])<int(props['control_retry_nanos'])==200000000
  else:assert not failures
  e['results'][label]={'case':case,'cases_run':1,'cases_passed':0 if failures else 1,'failures':failures,'properties':props,'raw_xml_sha':sha(raw)};save()
 stable();verify(deps);verify(dsos);verify(e['private_before']);e['source_formal_private_and_dependencies_stable']=True;e['fd_after']=len(list(Path('/proc/self/fd').iterdir()));e['threads_after']=len(list(Path('/proc/self/task').iterdir()));assert e['fd_before']==e['fd_after'] and e['threads_before']==e['threads_after'];assert not e['forced'] and all(x['pid_gone'] and x['group_gone'] for x in e['commands']);e['state']='REAL_CONTROL_OCCUPIED_CAUSAL_RED_TWO_ASSERTS_AND_UPDATED_MIXED_PASS_GREEN_NOT_BUILT'
except Exception as ex:
 e.update(state='TOOL_SETUP_OR_UNEXPECTED_REGRESSION_PRESERVED_NO_RETRY',error=repr(ex));(out/'error.log').write_text(traceback.format_exc())
finally:
 save();print(json.dumps({'state':e['state'],'out':str(out),'results':e.get('results'),'error':e.get('error'),'forced':e['forced']}),flush=True)
 if e['state']!='REAL_CONTROL_OCCUPIED_CAUSAL_RED_TWO_ASSERTS_AND_UPDATED_MIXED_PASS_GREEN_NOT_BUILT':raise SystemExit(1)
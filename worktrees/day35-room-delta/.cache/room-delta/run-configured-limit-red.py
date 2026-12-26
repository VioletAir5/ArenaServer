from pathlib import Path
import os,sys,time,subprocess,signal,hashlib,json,shlex,re,xml.etree.ElementTree as ET,collections
if sys.argv[1:]!=['--run-lowcap-red']:raise SystemExit('Only --run-lowcap-red in root-released CPU window')
root=Path.cwd();cache=root/'.cache/room-delta';green=cache/'green';base='aa2c3b855edd466be59e82a6e9ba69b353c61ff9';out=cache/('configured-limit-red-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
manifest=json.loads((cache/'green-manifest.json').read_text());owned=list(manifest['files'])
e={'stage':'preflight','base':base,'directory':str(out),'commands':[],'product_red':False}
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def command(label,args,timeout=600,allow_failure=False):
 start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  print(json.dumps({'stage':label,'pid':p.pid,'directory':str(out)}),flush=True)
  try:rc=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
 row={'label':label,'command':args,'exit_code':rc,'elapsed_seconds':time.monotonic()-start,'pid_gone':not Path('/proc/'+str(p.pid)).exists()};e['commands'].append(row);save();print(json.dumps(row),flush=True)
 if rc and not allow_failure:raise RuntimeError(label+' tool/build failure; not product RED')
 return rc
try:
 assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base
 prior=cache/'overreservation-red-20261105-205606';original=json.loads((prior/'evidence.json').read_text());classification=json.loads((prior/'classification-audit.json').read_text())
 assert classification['no_fixture_or_tool_failure'] and classification['source_stable'] and classification['artifacts_stable']
 e['original_red_source']={p:sha(root/p) for p in owned}
 assert e['original_red_source']==original['source_before'],'Source moved since first RED'
 (out/'base.tar').write_bytes(subprocess.check_output(['git','archive',base]));(out/'prior-sensitive-red.json').write_text(json.dumps(classification,indent=2)+'\n')
 for name,candidate in [('services/lobby/src/RoomCoordinator.cpp',cache/'codec-only-co.cpp'),('tests/lobby/RoomCoordinatorTest.cpp',green/'tests/lobby/RoomCoordinatorTest.cpp')]:
  (root/name).write_bytes(candidate.read_bytes());os.utime(root/name,None)
 e['red_semantics']='Prior fixed 4MiB-only fallback; Authority actual-config getter not yet applied; new configured32KiB case'
 e['source_before']={p:sha(root/p) for p in owned};e['source_stat_before']={p:{'mtime_ns':(root/p).stat().st_mtime_ns,'ctime_ns':(root/p).stat().st_ctime_ns} for p in owned}
 for name in owned:
  p=out/'source'/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes((root/name).read_bytes())
 (out/'source.patch').write_bytes(subprocess.check_output(['git','diff','--binary']));save()
 needed={str(root/p) for p in owned if p.endswith('.cpp') and e['source_before'][p]!=e['original_red_source'][p]}
 e['expected_changed_tus']=sorted(needed);save()
 command('build-verbose',['cmake','--build','build','--parallel','2','--target','arena_lobby_authority_tests','arena_atomic_journal_tests','arena_lobby_room_coordinator_tests','--verbose'])
 compiles=[]
 for line in (out/'build-verbose.log').read_text().splitlines():
  try:args=shlex.split(line)
  except ValueError:continue
  compiler=next((i for i,arg in enumerate(args) if Path(arg).name in ('g++-15','c++','g++')),None)
  if compiler is not None and '-c' in args[compiler:] and '-o' in args[compiler:]:
   cwd=Path(args[1]) if args[0]=='cd' else root/'build';args=args[compiler:]
   src=(cwd/args[args.index('-c')+1]).resolve();obj=(cwd/args[args.index('-o')+1]).resolve();assert obj.is_file() and obj.is_relative_to(root/'build')
   dep=Path(str(obj)+'.d');headers={}
   if dep.exists():
    for value in shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1]):
     q=Path(value)
     if q.is_file() and q.suffix not in ('.cpp','.cc','.c'):headers[str(q)]=sha(q)
   compiles.append({'source':str(src),'source_sha256':sha(src),'actual_verbose_command':line,'object':str(obj),'object_sha256':sha(obj),'object_mtime_ns':obj.stat().st_mtime_ns,'dependency':str(dep),'dependency_sha256':sha(dep) if dep.exists() else None,'headers':headers})
 assert needed.issubset({r['source'] for r in compiles}),('Changed TU missing actual verbose compiler -c',needed-{r['source'] for r in compiles})
 artifacts={str(p):sha(p) for p in (root/'build').rglob('*') if p.is_file() and (p.suffix=='.a' or p.name in ('arena_lobby_authority_tests','arena_atomic_journal_tests','arena_lobby_room_coordinator_tests'))}
 (out/'compiled-scope-audit.json').write_text(json.dumps({'translation_units':compiles,'changed_tus_have_actual_verbose_compile':True,'artifacts':artifacts,'source_before':e['source_before'],'flags_note':'Normal GCC15 Debug UBSan closure, actual -c commands retained; prior unchanged objects are not claimed freshly compiled'},indent=2)+'\n')
 e['compiled_tus']=len(compiles);e['artifacts_before_tests']=artifacts;save()
 inventory=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True));(out/'inventory.json').write_text(json.dumps(inventory,indent=2)+'\n')
 wanted='RoomCoordinator.ConfiguredRecordBudgetFallsBackWithoutStarvingCanonicalApply';assert wanted in {t['name'] for t in inventory['tests']}
 rc=command('focused-red',['ctest','--test-dir','build','--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'focused.xml'),'-R','^'+re.escape(wanted)+'$'],120,True)
 cases=ET.parse(out/'focused.xml').getroot().findall('.//testcase');assert len(cases)==1 and cases[0].attrib['name']==wanted
 failure=cases[0].find('failure');text=cases[0].findtext('system-out','')
 e['failure_text']=text;e['source_stable']=all(sha(root/p)==h for p,h in e['source_before'].items());e['artifacts_stable']=all(sha(p)==h for p,h in artifacts.items())
 # A fixture/setup exception is not this room-liveness RED.
 e['product_red']=bool(rc and failure is not None and 'Value of: s.until(' in text and 'fixture transaction failed' not in text and 'retainedLowerBound' not in text and 'room_id=8 incarnation=2 tick=2' in text and 'room_id=7 incarnation=1 tick=3' not in text)
 if not e['product_red']:raise RuntimeError('Result not yet classified as sensitive overreservation runtime RED; inspect output before proceeding')
 assert e['source_stable'] and e['artifacts_stable'];e['stage']='terminal sensitive overreservation RED; waiting before fixed GREEN';save();print(json.dumps({k:e.get(k) for k in ['directory','stage','product_red','compiled_tus','source_stable','artifacts_stable']}),flush=True)
except BaseException as ex:
 e['stage']='terminal tool/setup/assertion failure; not product RED unless independently reviewed';e['error']=repr(ex);save();print(json.dumps({'directory':str(out),'stage':e['stage'],'error':repr(ex)}),flush=True);raise
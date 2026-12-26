from pathlib import Path
import os,sys,time,subprocess,signal,hashlib,json,shlex,re,xml.etree.ElementTree as ET,collections
if sys.argv[1:]!=['--run-green']:raise SystemExit('Only --run-green after independently verified sensitive RED')
root=Path.cwd();cache=root/'.cache/room-delta';green=cache/'green';base='aa2c3b855edd466be59e82a6e9ba69b353c61ff9';out=cache/('green-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
manifest=json.loads((cache/'green-manifest.json').read_text());owned=list(manifest['files'])
e={'stage':'preflight','base':base,'directory':str(out),'commands':[],'product_green':False}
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
 if rc and not allow_failure:raise RuntimeError(label+' failed; inspect real output')
 return rc
try:
 assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base
 prior=sorted(cache.glob('configured-limit-red-*/evidence.json'))[-1].parent
 red=json.loads((prior/'evidence.json').read_text());assert red['product_red'] and red['source_stable'] and red['artifacts_stable'],red.get('stage')
 e['sensitive_red_evidence']=str(prior/'evidence.json');e['previous_source']={p:sha(root/p) for p in owned}
 assert e['previous_source']==red['source_before'],'Source moved after RED'
 for p in owned:
  candidate=green/p;assert sha(candidate)==manifest['files'][p]['green_sha256'],p
  if sha(root/p)!=sha(candidate):(root/p).write_bytes(candidate.read_bytes());os.utime(root/p,None)
 e['source_before']={p:sha(root/p) for p in owned};e['source_stat_before']={p:{'mtime_ns':(root/p).stat().st_mtime_ns,'ctime_ns':(root/p).stat().st_ctime_ns} for p in owned}
 for p in owned:
  dest=out/'source'/p;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes((root/p).read_bytes())
 (out/'base.tar').write_bytes(subprocess.check_output(['git','archive',base]));(out/'source.patch').write_bytes(subprocess.check_output(['git','diff','--binary']))
 e['git_status']=subprocess.check_output(['git','status','--short'],text=True)
 needed={str(root/p) for p in owned if p.endswith('.cpp') and e['source_before'][p]!=e['previous_source'][p]};e['changed_since_red']=sorted(needed);save()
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
   compiles.append({'source':str(src),'source_sha256':sha(src),'actual_verbose_command':line,'object':str(obj),'object_sha256':sha(obj),'object_mtime_ns':obj.stat().st_mtime_ns,'dependency':str(dep),'dependency_sha256':sha(dep) if dep.exists() else None,'headers':headers,'mapping_origin':'this GREEN build'})
 assert needed.issubset({r['source'] for r in compiles}),('Changed TU missing actual verbose -c',needed-{r['source'] for r in compiles})
 prior_paths=[cache/'red-mapfix-20261105-002009/compiled-scope-audit.json',cache/'overreservation-red-20261105-205606/compiled-scope-audit.json',prior/'compiled-scope-audit.json']
 scope={}
 for audit_path in prior_paths:
  for item in json.loads(audit_path.read_text())['translation_units']:
   if not Path(item['object']).is_file() or sha(item['object'])!=item['object_sha256']:continue
   if sha(item['source'])!=item['source_sha256']:continue
   if any(not Path(p).is_file() or sha(p)!=h for p,h in item['headers'].items()):continue
   row=dict(item);row['mapping_origin']=str(audit_path);scope[row['object']]=row
 for item in compiles:scope[item['object']]=item
 artifacts={str(p):sha(p) for p in (root/'build').rglob('*') if p.is_file() and (p.suffix=='.a' or p.name in ('arena_lobby_authority_tests','arena_atomic_journal_tests','arena_lobby_room_coordinator_tests'))}
 links={str(p):{'sha256':sha(p),'text':p.read_text()} for p in (root/'build').rglob('link.txt')}
 (out/'compiled-scope-audit.json').write_text(json.dumps({'translation_units':list(scope.values()),'this_build_compiles':compiles,'changed_tus_have_actual_verbose_compile':True,'artifacts':artifacts,'link_scripts':links,'source_before':e['source_before'],'flags_note':'Normal GCC15 Debug UBSan actual -c mappings, unchanged actual object/header/source matches reused with explicit origin; system SOs outside instrumentation scope'},indent=2)+'\n')
 e['compiled_tus']=len(compiles);e['mapped_scope_tus']=len(scope);e['artifacts_before_tests']=artifacts;save()
 inventory=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True));(out/'inventory.json').write_text(json.dumps(inventory,indent=2)+'\n')
 expected={'AtomicJournalTest.':25,'LobbyAuthorityTest.':33,'RoomCoordinator.':22};wanted=[]
 for prefix,count in expected.items():
  names=[t['name'] for t in inventory['tests'] if t['name'].startswith(prefix)];assert len(names)==count,(prefix,len(names),count);wanted+=names
 e['expected_registered_names']=wanted;save()
 rc=command('focused-full',['ctest','--test-dir','build','--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'focused.xml'),'-R','^('+'|'.join(re.escape(n) for n in wanted)+')$'],480,True)
 cases=ET.parse(out/'focused.xml').getroot().findall('.//testcase');assert collections.Counter(t.attrib['name'] for t in cases)==collections.Counter(wanted)
 e['failed']=[t.attrib['name'] for t in cases if t.find('failure') is not None or t.find('error') is not None];e['skipped']=[t.attrib['name'] for t in cases if t.find('skipped') is not None]
 e['source_stable']=all(sha(root/p)==h for p,h in e['source_before'].items());e['artifacts_stable']=all(sha(p)==h for p,h in artifacts.items())
 e['product_green']=not rc and not e['failed'] and not e['skipped'] and e['source_stable'] and e['artifacts_stable'];e['cases']=len(cases)
 e['stage']='terminal 80 focused GREEN' if e['product_green'] else 'terminal focused failure; diagnose without threshold changes';save();print(json.dumps({k:e.get(k) for k in ['directory','stage','product_green','cases','failed','skipped','compiled_tus','mapped_scope_tus','source_stable','artifacts_stable']}),flush=True)
 if not e['product_green']:raise RuntimeError('Not all 80 registered cases passed')
except BaseException as ex:
 e['stage']='terminal tool/setup/assertion failure; inspect actual per-stage evidence';e['error']=repr(ex);save();print(json.dumps({'directory':str(out),'stage':e['stage'],'error':repr(ex)}),flush=True);raise
from pathlib import Path
import os,sys,time,subprocess,signal,hashlib,json,shlex,re,xml.etree.ElementTree as ET,collections
if sys.argv[1:]!=['--run']:raise SystemExit('Only --run in root-authorized native CPU window')
root=Path.cwd();cache=root/'.cache/day35-observability';out=cache/('verification-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir();base='91c10856a44fccbf78211967480ecabf60bb252d'
owned=['shared/proto/room.proto','services/room/worker/src/RoomWorker.cpp','tests/room/RoomWorkerTest.cpp'];sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
e={'base':base,'stage':'preflight','directory':str(out),'commands':[],'red_sensitive':False,'green_pass':False}
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def command(phase,label,args,timeout=600,allow_failure=False):
 start=time.monotonic();dest=out/phase;dest.mkdir(exist_ok=True)
 with (dest/(label+'.log')).open('w') as log:
  p=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);print(json.dumps({'stage':phase+'/'+label,'pid':p.pid,'directory':str(out)}),flush=True)
  try:rc=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
 row={'phase':phase,'label':label,'command':args,'exit_code':rc,'elapsed_seconds':time.monotonic()-start,'pid':p.pid,'pid_gone':not Path('/proc/'+str(p.pid)).exists()};e['commands'].append(row);save();print(json.dumps(row),flush=True)
 if rc and not allow_failure:raise RuntimeError(phase+'/'+label+' tool/build/fixture failure; not desired RED')
 return rc

def snapshot(phase):
 dest=out/phase;dest.mkdir(exist_ok=True);sources={p:sha(root/p) for p in owned}
 for p in owned:
  q=dest/'source'/p;q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes((root/p).read_bytes())
 (dest/'source.patch').write_bytes(subprocess.check_output(['git','diff','--binary'],cwd=root))
 return sources

def audit(phase,expected):
 dest=out/phase;compiles=[]
 for line in (dest/'build-verbose.log').read_text().splitlines():
  try:args=shlex.split(line)
  except ValueError:continue
  ci=next((i for i,a in enumerate(args) if Path(a).name in ['g++-15','g++','c++']),None)
  if ci is not None and '-c' in args[ci:] and '-o' in args[ci:]:
   cwd=Path(args[1]) if args[0]=='cd' else root/'build';args=args[ci:];src=(cwd/args[args.index('-c')+1]).resolve();obj=(cwd/args[args.index('-o')+1]).resolve();assert obj.is_file()
   dep=Path(str(obj)+'.d');headers={}
   if dep.exists():
    for value in shlex.split(dep.read_text().replace(chr(92)+chr(10),' ').split(':',1)[1]):
     q=Path(value)
     if q.is_file() and q.suffix not in ['.cpp','.cc','.c']:headers[str(q)]=sha(q)
   compiles.append({'source':str(src),'source_sha256':sha(src),'actual_verbose_command':line,'object':str(obj),'object_sha256':sha(obj),'object_mtime_ns':obj.stat().st_mtime_ns,'dependency':str(dep),'dependency_sha256':sha(dep) if dep.exists() else None,'headers':headers})
 names={r['source'] for r in compiles};assert set(expected).issubset(names),('Missing actual -c',set(expected)-names)
 gen={str(p):{'sha256':sha(p),'mtime_ns':p.stat().st_mtime_ns} for p in (root/'build/shared/generated').glob('*') if p.is_file()}
 assert 'pending_operations' in (root/'build/shared/generated/room.pb.h').read_text()
 artifacts={str(p):sha(p) for p in (root/'build').rglob('*') if p.is_file() and (p.suffix=='.a' or p.name=='arena_room_worker_tests')}
 links={str(p):{'sha256':sha(p),'text':p.read_text()} for p in [root/'build/tests/room/CMakeFiles/arena_room_worker_tests.dir/link.txt',root/'build/services/room/worker/CMakeFiles/arena_room_worker.dir/link.txt']}
 result={'phase':phase,'fresh_translation_units':compiles,'generated_files':gen,'artifacts':artifacts,'link_scripts':links,'scope':'Only Worker target normal closure; unused target TUs are not claimed recompiled','flags':'Actual per-TU command recorded; Debug/UBSan expected for project C++ source; generated and external code flags only as observed'}
 (dest/'compiled-scope-audit.json').write_text(json.dumps(result,indent=2)+'\n');return result

def stable(sources,audit):
 return {'source_stable':all(sha(root/p)==h for p,h in sources.items()),'generated_stable':all(sha(p)==v['sha256'] for p,v in audit['generated_files'].items()),'artifacts_stable':all(sha(p)==h for p,h in audit['artifacts'].items())}
try:
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()==base
 changed=subprocess.check_output(['git','diff','--name-only'],cwd=root,text=True).splitlines();assert set(changed)=={owned[0],owned[2]},changed
 sem=json.loads((cache/'preflight-semantic-audit.json').read_text());assert sha(root/owned[1])==sem['worker_head_sha256'] and sha(cache/'RoomWorker.green.cpp')==sem['worker_cache_sha256'];e['semantic_preflight']=sem
 conf=(root/'build/CMakeCache.txt').read_text();assert 'ARENA_ENABLE_RPC_TESTS:BOOL=ON' in conf and 'ARENA_ENABLE_POSTGRES_TESTS:BOOL=ON' in conf and 'ARENA_ENABLE_UBSAN:BOOL=ON' in conf and 'CMAKE_BUILD_TYPE:STRING=Debug' in conf and '/usr/bin/g++-15' in conf
 (out/'CMakeCache.txt').write_text(conf);(out/'base.tar').write_bytes(subprocess.check_output(['git','archive',base],cwd=root));save()
 # Refresh every RED input mtime without changing any content; this
 # forces actual protoc and Worker/Test compile mappings, not stale .o.
 for p in owned:(root/p).write_bytes((root/p).read_bytes());os.utime(root/p,None)
 red_source=snapshot('red');e['red_source']=red_source;save()
 command('red','build-verbose',['cmake','--build','build','--parallel','2','--target','arena_room_worker_tests','--verbose'])
 red_audit=audit('red',[str(root/owned[1]),str(root/owned[2]),str(root/'build/shared/generated/room.pb.cc')]);e['red_fresh_tus']=len(red_audit['fresh_translation_units']);save()
 inv=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],cwd=root,text=True));(out/'red/inventory.json').write_text(json.dumps(inv,indent=2)+'\n')
 wanted='RoomWorker.HealthRpcExposesPhysicalQueueAndDropsWhileCpuIsPaused';assert wanted in {t['name'] for t in inv['tests']}
 rc=command('red','focused',['ctest','--test-dir','build','--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'red/focused.xml'),'-R','^'+re.escape(wanted)+'$'],120,True)
 cases=ET.parse(out/'red/focused.xml').getroot().findall('.//testcase');assert len(cases)==1 and cases[0].attrib['name']==wanted;case=cases[0];txt=case.findtext('system-out','')
 expected_fail=['health.stats().pending_operations()','health.stats().pending_bytes()','health.stats().computing()','health.stats().dropped()','health.stats().max_round_operations()']
 e['red_sensitive']=bool(rc and case.find('failure') is not None and all(t in txt for t in expected_fail) and 'Actual: 0' in txt and 'real Room RPC fixture timed out' not in txt and 'C++ exception' not in txt)
 e['red_stability']=stable(red_source,red_audit);assert all(e['red_stability'].values());save()
 if not e['red_sensitive']:raise RuntimeError('New case did not produce expected real default-zero RED; inspect fixture/output, no GREEN apply')
 # Only after the real six-field RED, apply exact reviewed cache bytes.
 (root/owned[1]).write_bytes((cache/'RoomWorker.green.cpp').read_bytes());os.utime(root/owned[1],None)
 green_source=snapshot('green');e['green_source']=green_source;save()
 command('green','build-verbose',['cmake','--build','build','--parallel','2','--target','arena_room_worker_tests','--verbose'])
 green_audit=audit('green',[str(root/owned[1])]);e['green_fresh_tus']=len(green_audit['fresh_translation_units']);save()
 inv=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],cwd=root,text=True));(out/'green/inventory.json').write_text(json.dumps(inv,indent=2)+'\n')
 names=[t['name'] for t in inv['tests'] if t['name'].startswith('RoomWorker.')];assert len(names)==28,len(names)
 boundaries=['ArchitectureBoundaryLint','ArchitectureBoundaryContract'];assert set(boundaries).issubset({t['name'] for t in inv['tests']});names+=boundaries;e['green_expected_names']=names;save()
 rc=command('green','focused-full',['ctest','--test-dir','build','--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'green/focused.xml'),'-R','^('+'|'.join(re.escape(n) for n in names)+')$'],360,True)
 cases=ET.parse(out/'green/focused.xml').getroot().findall('.//testcase');assert collections.Counter(c.attrib['name'] for c in cases)==collections.Counter(names)
 e['green_failed']=[c.attrib['name'] for c in cases if c.find('failure') is not None or c.find('error') is not None];e['green_skipped']=[c.attrib['name'] for c in cases if c.find('skipped') is not None];e['green_stability']=stable(green_source,green_audit)
 e['green_pass']=not rc and not e['green_failed'] and not e['green_skipped'] and all(e['green_stability'].values());e['green_cases']=len(cases)
 e['diff_check']=subprocess.run(['git','diff','--check'],cwd=root,capture_output=True,text=True).returncode;e['all_children_terminal']=all(c['pid_gone'] for c in e['commands']);assert e['diff_check']==0 and e['all_children_terminal']
 e['stage']='terminal true health RED->30GREEN' if e['green_pass'] else 'terminal GREEN regression failure; preserve source and diagnose';save();print(json.dumps({k:e.get(k) for k in ['directory','stage','red_sensitive','red_fresh_tus','green_pass','green_cases','green_failed','green_skipped','green_fresh_tus','red_stability','green_stability','all_children_terminal']}),flush=True)
 if not e['green_pass']:raise RuntimeError('Registered Worker28+Boundary2 not all GREEN')
except BaseException as ex:
 e['stage']='terminal tool/setup/fixture/assertion failure; no unverified RED/GREEN claim';e['error']=repr(ex);save();print(json.dumps({'directory':str(out),'stage':e['stage'],'error':repr(ex)}),flush=True);raise
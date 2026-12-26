from pathlib import Path
import os,sys,time,subprocess,signal,hashlib,json,shlex,re,xml.etree.ElementTree as ET,collections,tarfile
if sys.argv[1:]!=['--run']:raise SystemExit('Use --run only in Root released CPU window')
root=Path.cwd();base='aa2c3b855edd466be59e82a6e9ba69b353c61ff9';out=root/'.cache/room-delta'/('red-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
e=dict(base=base,stage='preflight',run_dir=str(out),commands=[],slow_adapter=True,product_red=False)
owned=json.loads((root/'.cache/room-delta/base-manifest.json').read_text())['source']
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def command(label,args,timeout=180,allow_failure=False):
 start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  print(json.dumps(dict(stage=label,pid=p.pid,directory=str(out))),flush=True)
  try:rc=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
 row=dict(label=label,command=args,exit_code=rc,elapsed_seconds=time.monotonic()-start,pid_gone=not Path('/proc/'+str(p.pid)).exists());e['commands'].append(row);save();print(json.dumps(row),flush=True)
 if rc and not allow_failure:raise RuntimeError(label+' tool/build failure, not product RED')
 return rc
try:
 assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base
 changed=subprocess.check_output(['git','diff','--name-only'],text=True).splitlines();assert set(changed).issubset(owned),changed
 e['source_before']={p:sha(root/p) for p in owned};e['source_stat_before']={p:dict(mtime_ns=(root/p).stat().st_mtime_ns,ctime_ns=(root/p).stat().st_ctime_ns) for p in owned}
 for name in owned:
  p=out/'source'/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes((root/name).read_bytes())
 (out/'source.patch').write_bytes(subprocess.check_output(['git','diff','--binary']));(out/'base.tar').write_bytes(subprocess.check_output(['git','archive',base]));save()
 normal={}
 for line in Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/build/CMakeCache.txt').read_text().splitlines():
  if line.startswith(('#','//')) or ':' not in line or '=' not in line:continue
  name,rest=line.split(':',1);typ,value=rest.split('=',1);normal[name]=(typ,value)
 inherited={k:v for k,v in normal.items() if k.startswith('ARENA_') and v[0]!='INTERNAL'}
 for k in ('ARENA_POSTGRES_BIN','ARENA_POSTGRES_SHARE','ARENA_POSTGRES_TEST_PYTHON','ARENA_RUNTIME_TEST_PYTHON'):assert Path(inherited[k][1]).exists(),k
 for k in ('ARENA_ENABLE_RPC_TESTS','ARENA_ENABLE_POSTGRES_TESTS','ARENA_ENABLE_UBSAN'):assert inherited[k][1]=='ON'
 inherited['FETCHCONTENT_SOURCE_DIR_GOOGLETEST']=('PATH',normal['FETCHCONTENT_SOURCE_DIR_GOOGLETEST'][1]);inherited['FETCHCONTENT_FULLY_DISCONNECTED']=('BOOL','ON')
 for k in ('Python','Python3'):
  value=normal.get(k+'_EXECUTABLE',normal.get('_'+k+'_EXECUTABLE'))
  if value:inherited[k+'_EXECUTABLE']=('FILEPATH',value[1])
 e['inherited_normal_config']={k:dict(type=v[0],value=v[1]) for k,v in inherited.items()};save()
 command('configure',['cmake','--preset','gcc15']+[f'-D{k}:{typ}={value}' for k,(typ,value) in inherited.items()],timeout=180)
 command('build-verbose',['cmake','--build','build','--target','arena_lobby_authority_tests','arena_atomic_journal_tests','--parallel','2','--verbose'],timeout=1800)
 log=(out/'build-verbose.log').read_text();compiles=[]
 for line in log.splitlines():
  try:args=shlex.split(line)
  except ValueError:continue
  if args and Path(args[0]).name in ('g++-15','c++','g++') and '-c' in args and '-o' in args:
   src=args[args.index('-c')+1];obj=args[args.index('-o')+1]
   # CMake launches from the build root or a target subdirectory.
   candidates=[root/'build'/obj]+list((root/'build').rglob(Path(obj).name))
   objects=[p.resolve() for p in candidates if p.is_file() and str(p).endswith(obj)]
   objects=list(dict.fromkeys(objects));assert len(objects)==1,(src,obj,objects)
   dep=Path(str(objects[0])+'.d');headers={}
   if dep.exists():
    for value in shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1]):
     q=Path(value)
     if q.is_file() and q.suffix not in ('.cpp','.cc','.c'):headers[str(q)]=sha(q)
   compiles.append(dict(source=src,source_sha256=sha(src),actual_verbose_command=line,object=str(objects[0]),object_sha256=sha(objects[0]),object_mtime_ns=objects[0].stat().st_mtime_ns,dependency=str(dep),dependency_sha256=sha(dep) if dep.exists() else None,headers=headers))
 needed={str(root/p) for p in changed if p.endswith('.cpp')};assert needed.issubset({r['source'] for r in compiles}),('Changed TU missing actual verbose compile',needed-{r['source'] for r in compiles})
 artifacts={}
 for p in (root/'build').rglob('*'):
  if p.is_file() and (p.suffix=='.a' or p.name in ('arena_lobby_authority_tests','arena_atomic_journal_tests')):artifacts[str(p)]=sha(p)
 audit=dict(translation_units=compiles,changed_tus_have_actual_verbose_compile=True,artifacts=artifacts,source_before=e['source_before'],flags_note='Actual normal GCC15 Debug/UBSan per-TU commands recorded; GTest/system external flags not extrapolated.')
 (out/'compiled-scope-audit.json').write_text(json.dumps(audit,indent=2)+'\n');e['compiled_tus']=len(compiles);e['artifacts_before_tests']=artifacts;save()
 inventory=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True));(out/'inventory.json').write_text(json.dumps(inventory,indent=2)+'\n')
 wanted=['LobbyAuthorityTest.RoomOnlyNoopRetainsDomainAfterRealSync','LobbyAuthorityTest.RoomOnlyPruneDoesNotRewriteUnchangedDomain','LobbyAuthorityTest.RoomOnlyEntryCannotAdmitPublicIngress','AtomicJournalTest.WholeProofRejectsForeignChangedNamespaces','AtomicJournalTest.WholeProofRequiresActualIdentityAndPredecessor','AtomicJournalTest.WholeProofNoopStillWaitsForPhysicalSync']
 names={t['name'] for t in inventory['tests']};assert set(wanted).issubset(names),set(wanted)-names
 expression='^('+'|'.join(re.escape(n) for n in wanted)+')$'
 command('focused-red',['ctest','--test-dir','build','--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'focused.xml'),'-R',expression],timeout=120,allow_failure=True)
 cases=ET.parse(out/'focused.xml').getroot().findall('.//testcase');assert collections.Counter(t.attrib['name'] for t in cases)==collections.Counter(wanted)
 failed=[t.attrib['name'] for t in cases if t.find('failure') is not None or t.find('error') is not None];e['focused_failed']=failed;e['focused_count']=len(cases)
 expected_failures={'LobbyAuthorityTest.RoomOnlyNoopRetainsDomainAfterRealSync','LobbyAuthorityTest.RoomOnlyPruneDoesNotRewriteUnchangedDomain'}
 e['product_red']=set(failed)==expected_failures and not any(t.find('skipped') is not None for t in cases)
 if not e['product_red']:raise RuntimeError('Focused result differs from expected runtime-sensitive RED; preserve and diagnose without threshold changes')
 journal=[t['name'] for t in inventory['tests'] if t['name'].startswith('AtomicJournalTest.')];assert len(journal)>3
 e['expected_journal_names']=journal;save()
 command('journal-full',['ctest','--test-dir','build','--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'journal.xml'),'-R','^AtomicJournalTest\\.'],timeout=240)
 cases=ET.parse(out/'journal.xml').getroot().findall('.//testcase');assert collections.Counter(t.attrib['name'] for t in cases)==collections.Counter(journal)
 assert not any(t.find('failure') is not None or t.find('error') is not None or t.find('skipped') is not None for t in cases)
 e['journal_cases_passed']=len(cases);e['source_stable']=all(sha(root/p)==h for p,h in e['source_before'].items());e['artifacts_stable']=all(sha(p)==h for p,h in artifacts.items());assert e['source_stable'] and e['artifacts_stable']
 e['stage']='terminal runtime RED confirmed; Journal full GREEN';save();print(json.dumps({k:e.get(k) for k in ('run_dir','stage','product_red','focused_count','focused_failed','journal_cases_passed','compiled_tus','source_stable','artifacts_stable')}),flush=True)
except BaseException as ex:
 e['stage']='terminal tool/setup/assertion failure; inspect before claiming product RED';e['error']=repr(ex);save();print(json.dumps(dict(directory=str(out),stage=e['stage'],error=repr(ex))),flush=True);raise
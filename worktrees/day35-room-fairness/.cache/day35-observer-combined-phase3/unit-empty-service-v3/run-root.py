from pathlib import Path
import json,subprocess,hashlib,time,os,shlex,re,traceback,datetime,secrets
C=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan');D=C/'.cache/day35-observer-combined-phase3/unit-empty-service-v3';B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
head='5a1708fc2e0fabf5c17978d9936fde1c440a97df'
for repo in (C,M):
 assert subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip()==head
 assert not subprocess.check_output(['git','-C',str(repo),'status','--porcelain'],text=True)
manifest=D/'root-source-manifest.json';m=json.loads(manifest.read_text());assert sha(D/'CombinedObserverProbe.cpp')==m['source_sha256']
review=D/'source-review-v3.json';assert sha(review)=='58249a14193240c62a445a5e60adba30e8df82acf65b5528052b576b6c996ce8'
protected=json.loads(Path(m['prior_manifest_path']).read_text())['source_and_provenance_pins']
for name,h in protected.items():assert sha(name)==h,name
probe=C/'.cache/day35-observer-allocation-probe-v2/libarena_allocation_probe.so';api=C/'.cache/day35-observer-allocation-probe-v2/allocation_probe.h';assert sha(probe)=='76096337b9f9280c51c3680f7eea6951c88690ea0e5a3088f9f1c7e489ee6bae' and sha(api)=='596be4097d8d357f8f4a84802b211f2bed59aa4333937095c562b30a3306b9bb'
ordinary=C/'.cache/day35-journal-unchanged-puts/normal-v2-20261119-162517/evidence.json';assert sha(ordinary)=='1c27c29f7634bf03173cb5b5a4e3363309c68133ddfa21349cdc86eed1459c1e'
oe=json.loads(ordinary.read_text());assert oe['cases']==341 and oe['state']=='ordinary_passed_not_acceptance'
for f,h in oe['source_pins'].items():assert sha(M/f)==h,f
R=D/('native-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(3));R.mkdir(mode=0o700)
E={'runner_sha256':sha(__file__),'state':'source_preflight_passed_compiling','source_commit':head,'scope':'onecaptureon actualemptyService UNIT only; no whole2MiB/SLO/Day35 claim','root_source_manifest_sha256':sha(manifest),'source_review_sha256':sha(review),'protected_inputs':protected,'steps':[],'combined_2MiB_verdict':None,'SLO_verdict':None,'source_pins':oe['source_pins'],'resources_before':{'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}}
def save():(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
save();(D/'active-native.json').write_text(json.dumps({'run':str(R)},indent=2)+'\n')
env={k:v for k,v in os.environ.items() if not k.startswith('LD_')};env['PYTHONDONTWRITEBYTECODE']='1'
def run(name,argv,cwd=M,environment=env):
 start=time.monotonic()
 with (R/(name+'.log')).open('wb') as out:
  child=subprocess.Popen(list(map(str,argv)),cwd=cwd,env=environment,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
  result=child.wait()
 row={'name':name,'argv':list(map(str,argv)),'cwd':str(cwd),'rc':result,'seconds':time.monotonic()-start,'log_sha256':sha(R/(name+'.log'))};E['steps'].append(row);save();print(json.dumps({'name':name,'rc':result,'seconds':row['seconds']}),flush=True)
 if result:raise RuntimeError('failed '+name)
def deps(p):
 text=p.read_text().replace(chr(92)+chr(10),' ').split(':',1)[1]
 return {str((Path(name) if Path(name).is_absolute() else M/Path(name)).resolve()) for name in shlex.split(text)}
try:
 run('format',['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--dry-run','--Werror',D/'CombinedObserverProbe.cpp'])
 commands=json.loads((B/'compile_commands.json').read_text());recipe=next(row for row in commands if row['file'].endswith('/NormalAckOperationsServerTest.cpp'))
 args=shlex.split(recipe['command']);base=[];i=0
 while i<len(args):
  if args[i]=='-o':i+=2;continue
  if args[i]=='-c':i+=2;continue
  base.append(args[i]);i+=1
 assert '-fsanitize=undefined' in base and not any('sanitize=address' in x or 'sanitize=thread' in x for x in base)
 base+=['-fno-access-control']
 sources=[D/'CombinedObserverProbe.cpp',C/'services/lobby/app/NormalAckOperations.cpp',C/'services/lobby/app/HotOfferOperations.cpp']
 closure=set()
 for n,source in enumerate(sources):
  run('discovery-'+str(n),base+['-MD','-MF',str(R/('discovery-'+str(n)+'.d')),'-o',str(R/('discovery-'+str(n)+'.o')),'-c',str(source)])
  closure|=deps(R/('discovery-'+str(n)+'.d'))
 before={f:sha(f) for f in closure};E['MD_closure']=before;E['source_and_provenance_before_final']=dict(protected);save()
 objects=[];final_closure=set()
 for n,source in enumerate(sources):
  obj=R/('final-'+str(n)+'.o');objects.append(obj)
  run('final-'+str(n),base+['-MD','-MF',str(R/('final-'+str(n)+'.d')),'-o',str(obj),'-c',str(source)])
  final_closure|=deps(R/('final-'+str(n)+'.d'))
 E['final_objects']={str(obj):sha(obj) for obj in objects};save()
 assert final_closure==closure
 for f,h in before.items():assert sha(f)==h,f
 link_path=B/'tests/lobby/CMakeFiles/arena_normal_ack_operations_server_tests.dir/link.txt';link=shlex.split(link_path.read_text());libdir=Path(recipe['directory']);flags=[];libs=[];i=1
 while i<len(link):
  token=link[i]
  if token=='-o':i+=2;continue
  if token.endswith('.o') or token.startswith('-Wl,--wrap='):i+=1;continue
  if token.startswith('-'):flags.append(token)
  else:
   path=Path(token);path=(path if path.is_absolute() else libdir/path).resolve();assert path.is_file(),str(path);libs.append(path)
  i+=1
 libpins={str(p):sha(p) for p in libs};E['link_inputs']=libpins;E['compile_recipe_sha256']=sha(B/'compile_commands.json');E['link_recipe_sha256']=sha(link_path)
 E['compiler_sha256']=sha(base[0]);save()
 elf=R/'combined-probe';mapfile=R/'combined-probe.map'
 run('link',[link[0],*flags,*map(str,objects),'-o',str(elf),*map(str,libs),'-ldl','-pthread','-Wl,-Map='+str(mapfile)])
 mapped=mapfile.read_text()
 assert not re.search(r'\.a\((LobbyService|Server)\.cpp\.o\)',mapped),'original actualdefinition archive member unexpectedly extracted'
 E['ELF_sha256']=sha(elf);E['map_sha256']=sha(mapfile);E['actual_definition_archive_members_unextracted']=True
 run('ldd',['/usr/bin/ldd',str(elf)])
 dsos={}
 for line in (R/'ldd.log').read_text().splitlines():
  match=re.search(r'(/[^\s]+)\s+\(',line)
  if match:dsos[str(Path(match.group(1)).resolve())]=sha(Path(match.group(1)).resolve())
 assert dsos and not any('libasan' in p or 'libtsan' in p for p in dsos)
 for path,h in dsos.items():
  if Path(path).name=='libc.so.6':assert h=='4ebb1967c395ca547dcfeaeeab7a2819724604a331aede44e8a749a7e1a4628e'
  if 'libprotobuf.so' in path:assert h=='4698f37e13553d965c752239367336d048d803453a236cdbb04b683cbe42b590'
  if 'libstdc++' in path:assert h=='7d03c9686574bad9ee3590450fc441481b2ee01c97ee13647a72cad0637143c8'
 E['loaded_DSO_candidate_pins']=dsos;save()
 root=R/'owned-root';root.mkdir(mode=0o700)
 source_pin=hashlib.sha256(json.dumps({'head':head,'MD':before,'libs':libpins,'source':sha(D/'CombinedObserverProbe.cpp')},sort_keys=True,separators=(',',':')).encode()).hexdigest()
 active_env=dict(env,LD_PRELOAD=str(probe),LD_DEBUG='libs',UBSAN_OPTIONS='halt_on_error=1:print_stacktrace=1')
 run('native',[str(elf),str(root),source_pin],environment=active_env)
 log=R/'native.log';assert log.stat().st_size<=1024*1024
 rows=[]
 for line in log.read_text(errors='replace').splitlines():
  if line.startswith('{'):rows.append(json.loads(line))
 E['native_rows']=rows
 summaries=[r for r in rows if r.get('scope')=='one-generation actual empty-Service combined UNIT'];assert len(summaries)==1 and summaries[0]['failures']==0 and summaries[0]['exceptions']==0
 actual_paths=set()
 for match in re.finditer(r'(?:calling init:|calling fini:)\s+(/[^\s]+)',log.read_text(errors='replace')):
  actual_paths.add(str(Path(match.group(1)).resolve()))
 assert actual_paths==set(dsos)|{str(probe.resolve())},('unboundloadedDSO',sorted(actual_paths-set(dsos)-{str(probe.resolve())}))
 for path in actual_paths:assert sha(path)==(sha(probe) if path==str(probe.resolve()) else dsos[path])
 assert Path(summaries[0]['tracer_dso']).resolve()==probe.resolve()
 assert sha(Path(summaries[0]['protobuf_dso']))=='4698f37e13553d965c752239367336d048d803453a236cdbb04b683cbe42b590'
 E['actually_loaded_DSO_pins']={path:sha(path) for path in actual_paths}
 phase=[r for r in rows if 'phase' in r];known=[r for r in rows if 'known' in r];witness=[r for r in rows if 'delete_witness' in r]
 assert phase and all(r['flags']==0 for r in phase) and known and all(r['freed_after_full_tail'] for r in known)
 assert len([r for r in known if r['known']=='actual-HotFunctor-materialization-only'])==1539
 assert len(witness)==1 and witness[0]['observed'] and witness[0]['block_live'] and witness[0]['capture_credit']==0
 for f,h in before.items():assert sha(f)==h,f
 for f,h in libpins.items():assert sha(f)==h,f
 for f,h in dsos.items():assert sha(f)==h,f
 for f,h in protected.items():assert sha(f)==h,f
 assert sha(probe)=='76096337b9f9280c51c3680f7eea6951c88690ea0e5a3088f9f1c7e489ee6bae'
 E['resources_after']={'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))};assert E['resources_before']==E['resources_after']
 E['state']='empty_Service_UNIT_passed_only_not_wholeheap_or_SLO'
except BaseException as error:
 E.update(state='failed_preserved',failure_type=type(error).__name__,failure=str(error));save();traceback.print_exc();raise
finally:save()
(D/'latest-qualified-unit.json').write_text(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json')},indent=2)+'\n')
print(json.dumps({'path':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'state':E['state'],'rows':len(E.get('native_rows',[])),'MD':len(E.get('MD_closure',{})),'whole2MiB':None}),flush=True)

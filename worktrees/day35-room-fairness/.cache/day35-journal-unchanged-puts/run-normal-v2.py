from pathlib import Path
import subprocess,json,hashlib,datetime,time,traceback,os,shlex
C=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan');D=C/'.cache/day35-journal-unchanged-puts'
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
manifest=D/'source-pins.formatted-v2.json';assert sha(manifest)=='1abdeda69e5e3a4d33113642a035c190fb9a91614710826f76088770a14a70ab';frozen=json.loads(manifest.read_text())
for f,h in frozen['source_pins'].items():assert sha(M/f)==h
R=D/('normal-v2-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));R.mkdir(mode=0o700)
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
files=subprocess.check_output(['git','ls-files'],cwd=M,text=True).splitlines()
pins={f:sha(M/f) for f in files if (M/f).is_file() and (f.endswith(('.h','.cpp','.proto','.cmake','.py')) or Path(f).name=='CMakeLists.txt')}
E={'scope':'ordinary existingDebugUBSan serial sharedJournal/Authority/Service/Migration/Coordinator/Worker regression; no new sanitizer or performance/Day35/2MiB acceptance','state':'running','base_head':'f82e47be7bcc0ed3582a2da8a2530d2a6f5351c7','build_directory':str(B),'candidate_manifest_sha256':sha(manifest),'source_pins':pins,'changed_source_pins':frozen['source_pins'],'prior_failed_fixture_test_preserved':str(D/'normal-20261119-161836/evidence.json'),'steps':[]}
def save():(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
save();(D/'active-normal.json').write_text(json.dumps({'run':str(R)},indent=2)+'\n')
targets={'arena_atomic_journal_tests':'tests/shared/persistence','arena_lobby_authority_tests':'tests/lobby','arena_lobby_service_tests':'tests/lobby','arena_room_migration_tests':'tests/lobby','arena_lobby_room_coordinator_tests':'tests/lobby','arena_room_worker_tests':'tests/room'}
def step(name,argv):
 t=time.monotonic()
 with (R/(name+'.log')).open('wb') as out:r=subprocess.run(argv,cwd=M,stdout=out,stderr=subprocess.STDOUT,env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1'))
 row={'name':name,'argv':list(map(str,argv)),'rc':r.returncode,'seconds':time.monotonic()-t,'log_sha256':sha(R/(name+'.log'))};E['steps'].append(row);save();print(json.dumps(row),flush=True)
 if r.returncode:raise RuntimeError('step failed '+name)
try:
 step('format',['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--dry-run','--Werror',*[str(M/f) for f in frozen['source_pins']]])
 step('build',['/usr/local/bin/cmake','--build',str(B),'--target',*targets,'-j2'])
 E['ELFs']={str(Path(folder)/name):sha(B/folder/name) for name,folder in targets.items()}
 closure={}
 for p in B.rglob('*.o.d'):
  for item in shlex.split(p.read_text().replace(chr(92)+chr(10),' ').split(':',1)[1]):
   path=Path(item)
   if not path.is_absolute():path=(M/path).resolve()
   assert path.is_file(),str(path);closure[str(path.resolve())]=sha(path)
 E['MD_closure']=closure;save()
 for name,folder in targets.items():
  step(name,[str(B/folder/name),'--gtest_output=json:'+str(R/(name+'.json'))])
  g=json.loads((R/(name+'.json')).read_text());assert g['failures']==0 and g['disabled']==0 and g['tests']>0
 E['cases']=sum(json.loads((R/(n+'.json')).read_text())['tests'] for n in targets);E['failed']=0
 for f,h in pins.items():assert sha(M/f)==h,f
 for f,h in E['ELFs'].items():assert sha(B/f)==h,f
 for f,h in closure.items():assert sha(f)==h,f
 E['source_and_ELF_stable']=True;E['state']='ordinary_passed_not_acceptance'
except BaseException as error:
 E.update(state='failed_preserved',failure_type=type(error).__name__,failure=str(error));save();traceback.print_exc();raise
finally:save()
(D/'latest-green-v2.json').write_text(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json')},indent=2)+'\n')
print('FINAL '+json.dumps({'path':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'cases':E.get('cases'),'state':E['state']}),flush=True)

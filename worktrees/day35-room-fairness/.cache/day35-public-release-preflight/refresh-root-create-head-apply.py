from pathlib import Path
import subprocess,json,hashlib,time,os,xml.etree.ElementTree as ET,shlex
C=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan');D=C/'.cache/day35-public-release-preflight';oldpath=D/'refresh-release-20261117-234432-469965/evidence.json';old=json.loads(oldpath.read_text());B=Path(old['build_directory']);R=D/('refresh-create-head-apply-'+time.strftime('%Y%m%d-%H%M%S'));R.mkdir(mode=0o700);sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();head=subprocess.check_output(['git','-C',str(M),'rev-parse','HEAD'],text=True).strip();assert head==json.loads((C/'.cache/day35-create-head-apply/commit.json').read_text())['commit']==subprocess.check_output(['git','-C',str(C),'rev-parse','HEAD'],text=True).strip()
for repo in [M,C]:assert not subprocess.check_output(['git','-C',str(repo),'status','--porcelain'],text=True)
files=subprocess.check_output(['git','-C',str(M),'ls-files','-z']).decode().rstrip('\0').split('\0');pins={f:sha(M/f) for f in files};assert all(sha(C/f)==h for f,h in pins.items());E={'state':'building','scope':'Release O3 NDEBUG noSan exact5ELFs +218 ordinary cases including Apply behind an already submitted all-Create batch; ordinary verification only','mirror_head':head,'source_pins':pins,'commands':[],'test_total':0,'test_failed':0,'build_directory':str(B),'resources_before':{'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))},'PG':False,'fault_injection':False,'formalDay35':False}
def save():(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
env={k:v for k,v in os.environ.items() if not k.startswith('LD_')};env['PYTHONDONTWRITEBYTECODE']='1'
def run(name,argv,timeout):
 start=time.monotonic()
 with (R/(name+'.log')).open('wb') as out:p=subprocess.run(argv,cwd=M,env=env,stdout=out,stderr=subprocess.STDOUT,timeout=timeout)
 if p.returncode: E['state']='failed'; E['failed_step']=name
 E['commands'].append({'name':name,'argv':argv,'cwd':str(M),'rc':p.returncode,'seconds':time.monotonic()-start,'log_sha256':sha(R/(name+'.log'))});save();print(name,p.returncode,flush=True);assert p.returncode==0,name
save()
configure=next(x['argv'] for x in old['commands'] if x['name']=='configure');build=next(x['argv'] for x in old['commands'] if x['name']=='build')+['arena_rpc_client_tests','arena_rpc_server_tests','arena_rpc_trace_tests','arena_replay_export','arena_room_migration_tests','arena_capacity_plan_tests','arena_lobby_authority_tests','arena_atomic_journal_tests'];run('configure',configure,120);run('build',build,600)
commands=json.loads((B/'compile_commands.json').read_text());cpp=[x for x in commands if Path(x['file']).suffix=='.cpp'];assert cpp and all('-O3' in x['command'] and '-DNDEBUG' in x['command'] and '-fsanitize' not in x['command'] and '-fno-access-control' not in x['command'] for x in cpp);E['compiler_commands_sha256']=sha(B/'compile_commands.json');E['cpp_compile_command_count']=len(cpp)
closure={}
for p in B.rglob('*.o.d'):
 text=p.read_text().replace('\\\n',' ').split(':',1)[1]
 for item in shlex.split(text):
  path=Path(item)
  if not path.is_absolute():path=(M/path).resolve()
  assert path.is_file(),str(path);closure[str(path.resolve())]=sha(path)
E['MD_closure']=closure;E['ELFs']={f:sha(B/f) for f in old['ELFs']}
for f in E['ELFs']:
 run('dynamic-'+Path(f).name,['/usr/bin/readelf','-d',str(B/f)],15);log=(R/('dynamic-'+Path(f).name+'.log')).read_text();assert 'libubsan' not in log and 'libasan' not in log
E['tests']={};tests=[(x['name'],x['argv'][0]) for x in old['commands'] if x['name'] in ['hot','normal','coordinator','server','hotops']]+[(n,str(B/'tests/shared/rpc'/f'arena_rpc_{n}_tests')) for n in ['client','rpc_server','trace']]
tests=[(n,exe.replace('arena_rpc_rpc_server_tests','arena_rpc_server_tests')) for n,exe in tests]
tests.append(('exact_cutoff',str(B/'tests/lobby/arena_room_migration_tests')))
tests.append(('capacity_plan',str(B/'tests/lobby/arena_capacity_plan_tests')))
tests.append(('authority_fast',str(B/'tests/lobby/arena_lobby_authority_tests')))
tests.append(('dual_splice',str(B/'tests/shared/persistence/arena_atomic_journal_tests')))
authority_fast='LobbyAuthorityTest.DisjointApplyAndCutoffShareOneDurableWrite:LobbyAuthorityTest.DomainOnlyCommitRetainsThePublishedRoomProjection:QueueLocalMaintenanceTest.ClosedRoomApplyRetainsCoreWithLiveMatchTicket:QueueLocalMaintenanceTest.QueuedGenericPulseStillRunsExternalMutationOnce:PendingControlMaintenanceTest.*:LobbyAuthorityTest.RoomOnlyPruneDoesNotRewriteUnchangedDomain'
capacity_case='RoomCapacityPlan.BufferedDataCanSetABatchLargerThanWorkerConcurrency'
exact=':'.join(('RoomMigrationTest.AcceptCostMatchesFullPlannerAndNeverChangesItsSeed','RoomMigrationTest.IntermediateWireLimitIsExactAndCannotBeRepairedByLaterPruning','RoomEncodingScratchTest.WireBoundariesMatchBatchedAndSequentialCanonicalDurability','CutoffBudget.ExactDualBoundsAreAtomicAndDuplicateOrWithdrawalPreservesOverlay'))
for name,exe in tests:
 xml=R/(name+'.xml');run(name,[exe,'--gtest_output=xml:'+str(xml)]+(['--gtest_filter='+exact] if name=='exact_cutoff' else (['--gtest_filter='+capacity_case] if name=='capacity_plan' else (['--gtest_filter='+authority_fast] if name=='authority_fast' else (['--gtest_filter=AtomicJournalTest.TwoSplicesShareOneBoundedDurableFrame'] if name=='dual_splice' else [])))),120);j=ET.parse(xml).getroot();count=int(j.attrib['tests']);failed=int(j.attrib['failures']);assert count=={'hot':6,'normal':40,'coordinator':68,'server':13,'hotops':15,'client':22,'rpc_server':34,'trace':6,'exact_cutoff':4,'capacity_plan':1,'authority_fast':8,'dual_splice':1}[name] and not failed and int(j.attrib.get('errors',0))==0 and int(j.attrib.get('disabled',0))==0;E['test_total']+=count;E['test_failed']+=failed;E['tests'][name]={'total':count,'failed':failed,'xml_sha256':sha(xml)};save()
assert E['test_total']==218 and not E['test_failed'];assert all(sha(M/f)==h for f,h in pins.items());assert all(sha(p)==h for p,h in closure.items());assert all(sha(B/f)==h for f,h in E['ELFs'].items());E['resources_after']={'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))};assert E['resources_after']==E['resources_before'];E['state']='ordinary_passed_not_acceptance';save();(D/'latest-create-head-apply.json').write_text(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json')},indent=2)+'\n');print(json.dumps({'path':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'cases':E['test_total'],'closure_files':len(closure),'state':E['state']}),flush=True)

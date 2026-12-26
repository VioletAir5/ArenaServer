from pathlib import Path
import subprocess,json,hashlib,time,os,signal,traceback,re,xml.etree.ElementTree as ET
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
D=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-public-release-preflight')
R=D/('refresh-release-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()));R.mkdir()
B=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-public-release-preflight/release-20261117-231044-456416/build')
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def snap():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
files=subprocess.check_output(['git','ls-files','-z','--cached','--others','--exclude-standard'],cwd=M).decode().split('\0')
pins={f:sha(M/f) for f in files if f and (M/f).is_file()}
E={'state':'running','scope':'Release O3/NDEBUG/noSan MDrefresh fromfreshbase after tested5a03 header/Stage/privateguard changes, actual5ELFs+132ordinarycases originaltimes. Notpublic6M/NORMAL1.2M/6stack/2MiB orDay35acceptance. Debug8sred preserved.','mirror_head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=M,text=True).strip(),'source_pins':pins,'commands':[],'resources_before':snap(),'PG':False,'fault_injection':False,'formalDay35':False}
def save():(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def check():
 for f,h in pins.items():assert sha(M/f)==h,('sourcechanged',f)
def gone(pid):
 try:os.killpg(pid,0);return False
 except ProcessLookupError:return True
def run(name,argv,cwd,timeout,allowed=(0,)):
 row={'name':name,'argv':list(map(str,argv)),'cwd':str(cwd)};E['commands'].append(row);save()
 with (R/(name+'.log')).open('wb') as out:
  env=dict(os.environ);env.pop('LD_PRELOAD',None);env.pop('LD_AUDIT',None)
  p=subprocess.Popen(row['argv'],cwd=cwd,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=env)
  row.update(pid=p.pid,birth=Path('/proc',str(p.pid),'stat').read_text().split(') ',1)[1].split()[19]);save()
  try:row['rc']=p.wait(timeout=timeout)
  except BaseException:
   if not gone(p.pid):os.killpg(p.pid,signal.SIGTERM)
   p.wait(timeout=10);raise
 row.update(reaped=True,group_gone=gone(p.pid),log_sha256=sha(R/(name+'.log')));save()
 text=(R/(name+'.log')).read_text(errors='replace')
 assert row['rc'] in allowed and row['group_gone'],(name,row['rc'],str(R/(name+'.log')),text[-5000:])
 return text
save()
try:
 check()
 targets=['ArenaAuth','ArenaRoom','ArenaLobby','ArenaServer','arena_public_hot_producer','arena_hot_offer_service_tests','arena_lobby_service_tests','arena_lobby_room_coordinator_tests','arena_normal_ack_operations_server_tests','arena_hot_offer_operations_tests']
 args=['/usr/local/bin/cmake','-S',M,'-B',B,'-DCMAKE_BUILD_TYPE=Release','-DCMAKE_CXX_COMPILER=/usr/bin/g++-15','-DARENA_ENABLE_UBSAN=OFF','-DARENA_ENABLE_POSTGRES_TESTS=OFF','-DARENA_ENABLE_REDIS_TESTS=OFF','-DARENA_ENABLE_RPC_TESTS=OFF','-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST=/home/wzt/ArenaServer/build/_deps/googletest-src','-DARENA_RUNTIME_TEST_PYTHON=/home/wzt/ArenaServer/.cache/storage-venv/bin/python']
 run('configure',args,M,90)
 run('build',['/usr/local/bin/cmake','--build',B,'--parallel','2','--target',*targets],M,900)
 db=json.loads((B/'compile_commands.json').read_text())
 commands=[r for r in db if r['file'].endswith(('.cpp','.cc'))]
 assert commands and all('-O3' in r['command'] and '-DNDEBUG' in r['command'] and '-fsanitize' not in r['command'] for r in commands)
 E['compiler_commands_sha256']=sha(B/'compile_commands.json');E['cpp_compile_command_count']=len(commands)
 E['ELFs']={}
 for f in ['services/auth/ArenaAuth','services/room/worker/ArenaRoom','services/lobby/ArenaLobby','services/gateway/app/ArenaServer','tests/lobby/arena_public_hot_producer']:
  elf=B/f;E['ELFs'][f]=sha(elf)
  text=run('dynamic-'+elf.name,['/usr/bin/readelf','-d',elf],M,15)
  assert not any(w in text for w in ['libubsan','libasan','libtsan'])
 E['tests']={}
 for label,target,file,count in [('hot','arena_hot_offer_service_tests','HotOfferServiceTest.cpp',6),('normal','arena_lobby_service_tests','LobbyServiceTest.cpp',37),('coordinator','arena_lobby_room_coordinator_tests','RoomCoordinatorTest.cpp',61),('server','arena_normal_ack_operations_server_tests','NormalAckOperationsServerTest.cpp',13),('hotops','arena_hot_offer_operations_tests','HotOfferOperationsTest.cpp',15)]:
  elf=B/'tests/lobby'/target;h=sha(elf)
  log=run(label,[elf,'--gtest_output=xml:'+str(R/(label+'.xml'))],M,180,(0,1))
  x=ET.parse(R/(label+'.xml')).getroot();cases=x.findall('.//testcase')
  expected=set(re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)',(M/'tests/lobby'/file).read_text()))
  assert {(a.get('classname'),a.get('name')) for a in cases}==expected and len(cases)==count
  assert not x.findall('.//skipped') and int(x.get('disabled','0'))==0 and sha(elf)==h
  E['tests'][label]={'count':count,'failed':len(x.findall('.//failure')),'binary_sha256':h};save()
 check();E['resources_after']=snap();assert E['resources_before']==E['resources_after']
 E['test_total']=sum(v['count'] for v in E['tests'].values());E['test_failed']=sum(v['failed'] for v in E['tests'].values())
 E['state']='ordinary_passed_not_acceptance' if E['test_failed']==0 else 'ordinary_failed_original_assertions'
 E['build_directory']=str(B);save();print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'tests':E['test_total'],'failed':E['test_failed'],'build':str(B)}),flush=True)
except BaseException as exc:
 E.update(state='failed',error=repr(exc),traceback=traceback.format_exc(),resources_after=snap());save();raise

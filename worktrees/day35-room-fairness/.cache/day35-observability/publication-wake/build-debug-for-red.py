from pathlib import Path
import json,hashlib,subprocess,datetime,time,os,signal,re,shlex,traceback
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=Path(__file__).resolve().parent;b=r/'build';m=json.loads((c/'source-manifest.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
out=c/('red-validation-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));out.mkdir();(c/'active-validation.txt').write_text(str(out)+'\n')
e={'state':'STARTED_NORMAL_BUILD_ONLY','out':str(out),'commands':[],'forced':False,'green_tests_run':False,'manifest_sha':sha(c/'source-manifest.json'),'owned':m['after'],'red':m['causal_red']}
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def stable():
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=r,text=True).strip()==m['base']
 assert all(sha(r/p)==v for p,v in m['after'].items())
 assert sha(m['causal_red']['path'])==m['causal_red']['sha']
def run(label,args,cwd=r,timeout=360):
 with (out/(label+'.log')).open('w') as f:
  p=subprocess.Popen(list(map(str,args)),cwd=cwd,stdout=f,stderr=subprocess.STDOUT,start_new_session=True);x={'label':label,'pid':p.pid,'argv':list(map(str,args)),'cwd':str(cwd)};e['commands'].append(x);save();print(json.dumps({'stage':label,'pid':p.pid,'out':str(out)}),flush=True)
  try:x['rc']=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   e['forced']=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   x['rc']=124
 x['pid_gone']=not Path('/proc',str(p.pid)).exists()
 try:os.killpg(p.pid,0);x['group_gone']=False
 except ProcessLookupError:x['group_gone']=True
 save();assert x['rc']==0,(label,x['rc']);return (out/(label+'.log')).read_text()
try:
 stable();e['source_before']={p:sha(r/p) for p in subprocess.check_output(['git','ls-files'],cwd=r,text=True).splitlines() if (r/p).is_file()};save()
 log=run('normal-build',['cmake','--build',str(b),'--parallel','2','--target','arena_lobby_authority_tests','arena_lobby_room_coordinator_tests','--verbose'])
 rows=[]
 for line in log.splitlines():
  try:args=shlex.split(line)
  except ValueError:continue
  if '-c' not in args or '-o' not in args:continue
  cwd=Path(args[1]) if args[0]=='cd' else b;argv=args[args.index('&&')+1:] if '&&' in args else args
  resolve=lambda n:Path(n) if Path(n).is_absolute() else (cwd/n).resolve()
  src=resolve(argv[argv.index('-c')+1]);obj=resolve(argv[argv.index('-o')+1]);dep=resolve(argv[argv.index('-MF')+1]) if '-MF' in argv else Path(str(obj)+'.d')
  assert src.is_file() and obj.is_file() and dep.is_file()
  headers={}
  for token in shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1]):
   p=Path(token) if Path(token).is_absolute() else (b/token).resolve()
   if p.is_file():headers[str(p.resolve())]=sha(p)
  rows.append({'source':str(src),'source_sha':sha(src),'object':str(obj),'object_sha':sha(obj),'dep':str(dep),'dep_sha':sha(dep),'argv':argv,'cwd':str(cwd),'actual_deps':headers})
 for required in ['services/lobby/src/LobbyAuthority.cpp','services/lobby/src/RoomCoordinator.cpp','tests/lobby/LobbyAuthorityTest.cpp','tests/lobby/RoomCoordinatorTest.cpp']:
  assert any(x['source']==str(r/required) for x in rows),required
 ah=str(r/'services/lobby/include/lobby/LobbyAuthority.h');e['actual_compilations']=rows;e['AH_dependent_compiled_TUs']=[x['source'] for x in rows if ah in x['actual_deps']]
 inv=run('ctest-inventory',['ctest','--test-dir',str(b),'--show-only=json-v1']);inventory=json.loads(inv)
 counts={}
 for target,count in [('arena_lobby_authority_tests',61),('arena_lobby_room_coordinator_tests',30)]:
  path=str(b/'tests/lobby'/target);names=[x['name'] for x in inventory['tests'] if x.get('command') and x['command'][0]==path];assert len(names)==count and len(set(names))==count,(target,len(names));counts[target]=names
 e['registered']=counts;stable();assert all(sha(r/p)==v for p,v in e['source_before'].items());assert all(x['pid_gone'] and x['group_gone'] for x in e['commands']) and not e['forced'];e['state']='NORMAL_BUILT_GREEN_TESTS_NOT_RUN_READY_FOR_PRIVATE_RED'
except Exception as x:
 e.update(state='BUILD_OR_SETUP_FAILURE_NOT_PRODUCT_RED',error=repr(x));(out/'error.log').write_text(traceback.format_exc())
finally:
 save();print(json.dumps({'state':e['state'],'out':str(out),'error':e.get('error'),'green_tests_run':False}),flush=True)
 if e['state']!='NORMAL_BUILT_GREEN_TESTS_NOT_RUN_READY_FOR_PRIVATE_RED':raise SystemExit(1)

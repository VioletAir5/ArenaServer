from pathlib import Path
import argparse,json,hashlib,subprocess,shlex,datetime,time,os,signal,re,io,tarfile
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
cache=Path(__file__).resolve().parent
plan=json.loads((cache/'plan.json').read_text())
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
parser=argparse.ArgumentParser()
mode=parser.add_mutually_exclusive_group(required=True)
mode.add_argument('--build',action='store_true');mode.add_argument('--run',action='store_true')
parser.add_argument('--build-dir',type=Path)
args=parser.parse_args()
parentPath=Path(plan['future_parent'])
parent=json.loads(parentPath.read_text())
stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')
out=cache/(('build-' if args.build else 'run-')+stamp);out.mkdir()
e={'state':'STARTED','mode':'build' if args.build else 'run','out':str(out),'commands':[],
'forced':False,'formal_slo':False,'parent_evidence':str(parentPath),'parent_evidence_sha':sha(parentPath),
'plan_sha':sha(cache/'plan.json'),'source_commit':plan['base_source_commit'],'runner_sha':sha(__file__),
'scope':plan['population']}
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def stable():
 assert not os.environ.get("LD_PRELOAD"),"bridge must not replace clocks/libraries"
 assert parent['source_commit']==plan['base_source_commit']
 assert 'terminal' in parent.get('stage','').lower() and not parent['forced']
 assert parent.get('pid_gone') and parent.get('physical_closed')
 assert sha(plan['parent_link_closure'])==plan['parent_link_closure_sha256']
 closure=json.loads(Path(plan['parent_link_closure']).read_text())
 assert parent['links'][1]==closure['helper_link']
 assert parent['fresh_compile_commands']==closure['fresh_compile_commands']
 assert parent['new_archive_hashes']==closure['effective_archive_hashes']
 assert len(plan['current_f0ba_new_archives'])==7
 for p,v in plan['historical_47eda_cache_sha'].items():assert sha(p)==v,p
 assert sha(parentPath)==e['parent_evidence_sha']
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()==plan['base_source_commit']
 assert not subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True).strip()
 assert sha(cache/'collector-real-bridge.cpp')==plan['bridge_sha256']
 assert sha(plan['collector'])==plan['collector_sha256']
 for p,v in parent['source_hashes'].items():assert sha(root/p)==v,p
 for p,v in parent['artifacts'].items():assert sha(p)==v,p
 for p,v in plan['current_f0ba_new_archives'].items():assert sha(p)==v,p
 for p,v in plan['actual_source_sha256'].items():assert sha(root/p)==v,p
def run(label,argv,cwd=root,timeout=60):
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(list(map(str,argv)),cwd=cwd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  rec={'label':label,'argv':list(map(str,argv)),'cwd':str(cwd),'pid':p.pid};e['commands'].append(rec);save()
  print(json.dumps({'label':label,'pid':p.pid,'out':str(out)}),flush=True)
  start=time.monotonic()
  try:rec['rc']=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   e['forced']=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rec['rc']=124
  rec['seconds']=time.monotonic()-start;rec['pid_gone']=not Path('/proc',str(p.pid)).exists()
  try:os.killpg(p.pid,0);rec['group_gone']=False
  except ProcessLookupError:rec['group_gone']=True
 save();return (out/(label+'.log')).read_text(),rec['rc']
def require_tool(label,argv,cwd=root,timeout=60):
 text,rc=run(label,argv,cwd,timeout);assert rc==0,(label,rc);return text
save()
try:
 stable()
 if args.build:
  archive=subprocess.check_output(['git','archive',plan['base_source_commit']],cwd=root)
  with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
   for p,v in parent['source_hashes'].items():assert hashlib.sha256(tar.extractfile(p).read()).hexdigest()==v,p
  oldsource=Path(parent['fresh_compile_commands'][-1][parent['fresh_compile_commands'][-1].index('-c')+1])
  origin=next(c for c in parent['fresh_compile_commands'] if Path(c[c.index('-c')+1]).name=='native-release66-co128-manual2s.cpp')
  oldsource=Path(origin[origin.index('-c')+1]);obj=out/'bridge.o';dep=out/'bridge.o.d';elf=out/'bridge'
  command=origin[:];command[command.index('-c')+1]=str(cache/'collector-real-bridge.cpp');command[command.index('-o')+1]=str(obj)
  for flag,value in [('-MF',dep),('-MT',obj)]:
   if flag in command:command[command.index(flag)+1]=str(value)
   else:command.extend([flag,str(value)])
  if '-MD' not in command:command.append('-MD')
  command.append('-I'+str(Path(plan['collector']).parent))
  assert '-O3' in command and '-DNDEBUG' in command and not any('-fsanitize' in a for a in command)
  e['compile_origin']=origin
  require_tool('compile',command,timeout=60)
  deps={}
  for token in shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1]):
   p=Path(token);p=p if p.is_absolute() else root/p;assert p.is_file();deps[str(p.resolve())]=sha(p)
  assert str(Path(plan['collector']).resolve()) in deps
  assert deps[str(root/'services/lobby/include/lobby/LobbyAuthority.h')]==plan['actual_source_sha256']['services/lobby/include/lobby/LobbyAuthority.h']
  for suffix in ['/lobby/LobbyAuthority.h','/lobby/AckLatencyHistogram.h','/lobby/RoomDirectory.h','/persistence/AtomicJournal.h']:
   assert any(p.endswith(suffix) for p in deps),suffix
  linkrec=next(c for c in parent['commands'] if c['label']=='link-helper');link=linkrec['command'][:]
  assert link.count(str(Path(plan['future_parent']).parent/'helper.o'))==1
  link=[str(obj) if a==str(Path(plan['future_parent']).parent/'helper.o') else str(elf) if a==str(Path(plan['future_parent']).parent/'helper') else a for a in link]
  link=[a for a in link if not a.startswith('-Wl,-Map=')];link.append('-Wl,-Map='+str(out/'bridge.map'))
  assert not any('gtest' in a or '--wrap' in a or '--allow-multiple' in a for a in link)
  expectednew=plan['current_f0ba_new_archives']
  for archive in expectednew:assert link.count(archive)==1,archive
  require_tool('link',link,Path(linkrec['cwd']))
  maptext=(out/'bridge.map').read_text()
  loads=[line.split(' ',1)[1].strip() for line in maptext.splitlines() if line.startswith('LOAD ')]
  loaded=[]
  for value in loads:
   p=Path(value) if Path(value).is_absolute() else (Path(linkrec['cwd'])/value).resolve()
   if p.is_file():loaded.append(str(p.resolve()))
  for archive in expectednew:
   assert archive in loaded,archive
   assert sum(Path(p).name==Path(archive).name for p in loaded)==1,archive
   for member in plan['required_extracted_members'][Path(archive).name]:
    assert archive+'('+member+')' in maptext,(archive,member)
  assert all(lib in loaded for lib in plan['current_f0ba_link_resources'])
  assert 'libarena_lobby_service.a(' not in maptext
  symbols=require_tool('nm',['nm','-C','--defined-only',str(elf)])
  assert sum(' T service::lobby::LobbyAuthority::subscribePublications(' in line for line in symbols.splitlines())==1
  assert sum(' T service::lobby::RoomDirectory::weakRecord(' in line for line in symbols.splitlines())==1
  assert 'testing::Test' not in symbols and '__wrap_fdatasync' not in symbols
  e['current_f0ba_map_proof']={'seven_correct_ABI_archive_extractions':expectednew,'original_link_resources':plan['current_f0ba_link_resources'],'all_original_link_resources_loaded':True,'new_subscribePublications_strong_definition':1,'no_service_member_extracted':True}

  ldd=require_tool('ldd',['ldd',str(elf)]);assert 'not found' not in ldd
  dsos={}
  for line in ldd.splitlines():
   if not line.strip() or 'linux-vdso' in line:continue
   m=re.search(r'(?:=>\s*)?(/[^\s]+)\s+\(',line);assert m,line
   p=Path(m.group(1)).resolve();dsos[str(p)]=sha(p)
  assert not any(s in p for p in dsos for s in ['libubsan','libasan','libtsan'])
  assert dsos==plan['expected_DSOs'], 'actual DSO closure changed'
  stable()
  e.update(state='BUILT_NOT_RUN',dependencies=deps,DSOs=dsos,ELF=str(elf),
   artifacts={str(p):sha(p) for p in [obj,dep,elf,out/'bridge.map']},
   compile_command=command,link_command=link,header_actual_d=True)
 else:
  assert args.build_dir and args.build_dir.resolve().is_relative_to(cache)
  built=json.loads((args.build_dir/'evidence.json').read_text());assert built['state']=='BUILT_NOT_RUN'
  assert built['source_commit']==plan['base_source_commit'] and built['plan_sha']==sha(cache/'plan.json')
  for group in ['dependencies','DSOs','artifacts']:
   assert all(sha(p)==v for p,v in built[group].items()),group
  state=out/'state';state.mkdir()
  with (cache/'run-once.claim').open('x') as claim:claim.write(str(out)+'\n')
  log,rc=run('bridge',[built['ELF'],str(state)],timeout=240)
  e['native_exit']=rc
  def fields(prefix):
   rows=[s for s in log.splitlines() if s.startswith(prefix)];assert len(rows)==1,(prefix,rows)
   return {k:int(v) if v.isdigit() else v for k,v in [t.split('=',1) for t in rows[0].split()[1:] if '=' in t]}
  summary=fields('BRIDGE_RESULT ');capture=fields('COHORT_CAPTURE ');instance=fields('AUTOMATIC_INSTANCE ')
  assert rc==0 and summary['accepted']==1
  assert summary['expected']==40 and summary['seen']==40 and summary['sample_count']==40
  assert not summary['missing'] and not summary['collector_errors'] and not summary['observer_failures'] and not summary['authority_failed']
  assert summary['callback_total']==summary['auto_applied']
  assert capture['end_reached']==1 and summary['physical_closed']==1
  assert summary['fd_before']==summary['fd_after'] and summary['threads_before']==summary['threads_after']
  assert instance['worker_uuid_preserved']==1 and instance['bound']==1
  assert instance['T0_ns']-instance['warm_start_ns']==10_000_000_000 and instance['T1_ns']-instance['T0_ns']==1_000_000_000
  assert log.count('OWNERS_BARRIER proven=1')==2 and log.count('PHYSICAL_BARRIER proven=1')==1
  assert not e['forced'] and all(c['pid_gone'] and c['group_gone'] for c in e['commands'])
  stable()
  for group in ['dependencies','DSOs','artifacts']:
   assert all(sha(p)==v for p,v in built[group].items()),group
  e.update(state='REAL_BRIDGE_PASS_NOT_FORMAL_SLO',result=summary,cohort_capture=capture,automatic_instance=instance,
   build_evidence=str(args.build_dir/'evidence.json'),build_evidence_sha=sha(args.build_dir/'evidence.json'),
   late_ACK_injection=False,physical_closed=True,source_and_artifacts_stable=True)
except Exception as exc:
 e.update(state='TOOL_OR_BRIDGE_VALIDATION_FAILURE_NO_RETRY',error=repr(exc))
 import traceback
 (out/'error.log').write_text(traceback.format_exc())
finally:
 save();print(json.dumps({'state':e['state'],'out':str(out),'error':e.get('error'),'formal_slo':False}),flush=True)
raise SystemExit(0 if e['state'] in ['BUILT_NOT_RUN','REAL_BRIDGE_PASS_NOT_FORMAL_SLO'] else 1)

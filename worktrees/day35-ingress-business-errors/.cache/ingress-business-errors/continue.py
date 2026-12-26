#!/usr/bin/env python3
"""Prepare a pinned plan; native work requires an explicit --execute --plan PATH."""
import pathlib,subprocess,json,hashlib,shlex,os,time,datetime,signal,traceback,re,argparse,xml.etree.ElementTree as ET
ROOT=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-ingress-business-errors')
CAN=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
CACHE=ROOT/'.cache/ingress-business-errors'
HEAD='3d68d9b34875221eb9b50e89f328b06e03ef8721'
REF=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-registry-restore-index-reuse/.cache/registry-restore-validation/continuation-20261106-182959/evidence.json')
PROD={'authority':['LobbyAuthority.cpp','RoomIngress.cpp'],'service':['LobbyService.cpp'],'coordinator':['RoomCoordinator.cpp'],'archiver':['ReplayArchiver.cpp']}
SUITES=[('AH','arena_lobby_authority_tests','LobbyAuthorityTest.cpp'),('Service','arena_lobby_service_tests','LobbyServiceTest.cpp'),('Co','arena_lobby_room_coordinator_tests','RoomCoordinatorTest.cpp')]
def sha(p):return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def stamp():return datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')+'-'+str(os.getpid())
def read(cmd,cwd=ROOT):return subprocess.check_output(cmd,cwd=cwd,text=True).strip()
def sources():
 names=read(['git','ls-files','-z']).split('\0');names+=['services/lobby/src/RoomIngress.h','services/lobby/src/RoomIngress.cpp']
 return {n:sha(ROOT/n) for n in sorted(set(names)) if n and (ROOT/n).is_file()}
def members(path):
 # GNU/BSD archive metadata is read without launching ar during plan preparation.
 result=[];longnames=b''
 with pathlib.Path(path).open('rb') as f:
  assert f.read(8)==b'!<arch>\n',path
  while True:
   h=f.read(60)
   if not h:break
   assert len(h)==60 and h[-2:]==b'`\n'
   name=h[:16].decode().strip();size=int(h[48:58]);data=f.read(size)
   assert len(data)==size
   if size%2:f.read(1)
   if name=='//':longnames=data;continue
   if name in ('/','/SYM64/'):continue
   if name.startswith('#1/'):
    n=int(name[3:]);name=data[:n].decode().rstrip('\0');data=data[n:]
   elif name.startswith('/') and name[1:].isdigit():name=longnames[int(name[1:]):].split(b'/\n',1)[0].decode()
   else:name=name.rstrip('/')
   result.append({'member':name,'sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data)})
 assert len(result)==len({x['member'] for x in result}),path
 return result
def prepare():
 assert read(['git','rev-parse','HEAD'])==HEAD
 ref=json.loads(REF.read_text());cc=json.loads((CAN/'build/compile_commands.json').read_text())
 plan={'state':'SOURCE_ONLY_PLAN_NOT_RUN','base':HEAD,'root':str(ROOT),'canonical':str(CAN),'runner':str(pathlib.Path(__file__).resolve()),'runner_sha256':sha(__file__),'reference':str(REF),'reference_sha256':sha(REF),'sources':sources(),'compiles':[],'archives':[],'links':[],'inherited':{},'inventories':{},'timeouts':{'global_seconds':900,'compile_seconds':240,'link_seconds':90,'suite_seconds':180},'scope':'Three ordinary component gtest executables only; no real service, PostgreSQL, process restart fault, benchmark, new sanitizer or product wrapper.'}
 for key,names in PROD.items():
  plan['archives'].append({'path':'{OUT}/lib'+key+'.a','members':names and [n+'.o' for n in names]})
  for name in names:
   rel='services/lobby/src/'+name;template='services/lobby/src/LobbyAuthority.cpp' if name=='RoomIngress.cpp' else rel
   c=next(x for x in cc if x['file']==str(CAN/template));a=shlex.split(c['command']);obj='{OUT}/'+name+'.o';a[a.index('-o')+1]=obj;a[a.index('-c')+1]=str(ROOT/rel);a[1:1]=['-I'+str(ROOT/'services/lobby/include'),'-I'+str(ROOT/'services/lobby/src')];a+=['-MD','-MF',obj+'.d'];plan['compiles'].append({'source':rel,'object':obj,'argv':a,'cwd':c['directory']})
 replacement={'libarena_lobby_authority.a':'{OUT}/libauthority.a','libarena_lobby_service.a':'{OUT}/libservice.a','libarena_lobby_room_coordinator.a':'{OUT}/libcoordinator.a','libarena_lobby_replay_archiver.a':'{OUT}/libarchiver.a','libarena_lobby_core.a':ref['archive'],'libarena_lobby_migration.a':next(x for x in ref['inherited_after'] if x.endswith('libarena_lobby_migration.a'))}
 for label,target,name in SUITES:
  rel='tests/lobby/'+name;c=next(x for x in cc if x['file']==str(CAN/rel));a=shlex.split(c['command']);obj='{OUT}/'+name+'.o';a[a.index('-o')+1]=obj;a[a.index('-c')+1]=str(ROOT/rel);a[1:1]=['-I'+str(ROOT/'services/lobby/include'),'-I'+str(ROOT/'services/lobby/src')];a+=['-MD','-MF',obj+'.d'];plan['compiles'].append({'source':rel,'object':obj,'argv':a,'cwd':c['directory']})
  text=(ROOT/rel).read_text();names=[m.group(1)+'.'+m.group(2) for m in re.finditer(r'TEST(?:_F)?\(\s*(\w+)\s*,\s*(\w+)\s*\)',text)];assert len(names)==len(set(names));plan['inventories'][label]=names
  cwd=CAN/'build/tests/lobby';a=shlex.split((cwd/'CMakeFiles'/(target+'.dir/link.txt')).read_text());a[a.index('-o')+1]='{OUT}/'+label
  for i,v in enumerate(a):
   if v.endswith(name+'.o'):a[i]=obj
   elif v.endswith('.a') or '.so' in v:
    q=str((cwd/v).resolve());a[i]=replacement.get(pathlib.Path(v).name,q)
    if not a[i].startswith('{OUT}'):
     q=str(pathlib.Path(a[i]).resolve());a[i]=q;plan['inherited'][q]={'sha256':sha(q),'members':members(q) if q.endswith('.a') else []}
  if label=='Co':a.append('-Wl,--wrap=fdatasync')
  a.append('-Wl,-Map={OUT}/'+label+'.map');plan['links'].append({'label':label,'argv':a,'cwd':str(cwd),'binary':'{OUT}/'+label})
 assert [len(plan['inventories'][k]) for k,_,_ in SUITES]==[76,32,37]
 union=[n for v in plan['inventories'].values() for n in v];assert len(union)==len(set(union))==145
 plan['union_unique']=145
 plan['closure']={'inherited_archives':sum(p.endswith('.a') for p in plan['inherited']),'inherited_archive_members':sum(len(v['members']) for v in plan['inherited'].values()),'fresh_archives':4,'fresh_archive_members':sum(len(v['members']) for v in plan['archives']),'fresh_translation_units':len(plan['compiles']),'fresh_header_callers':['LobbyAuthority.cpp','RoomIngress.cpp','LobbyService.cpp','RoomCoordinator.cpp','ReplayArchiver.cpp','LobbyAuthorityTest.cpp','LobbyServiceTest.cpp','RoomCoordinatorTest.cpp'],'actual_dependency_proof':'Each freshly generated .d must name the isolated LobbyAuthority.h; all such users in this link closure are fresh. No inherited archive contains these replaced members; LobbyService and AH archive construction use only the listed actual fresh members.'}
 path=CACHE/('plan-'+stamp()+'.json');path.write_text(json.dumps(plan,indent=2)+'\n');print(json.dumps({'plan':str(path),'sha256':sha(path),'closure':plan['closure'],'inventories':{k:len(v) for k,v in plan['inventories'].items()}}));return path

def proc(pid):
 try:s=pathlib.Path('/proc',str(pid),'stat').read_text();a=s[s.rfind(')')+2:].split();return {'pid':pid,'state':a[0],'ppid':int(a[1]),'pgid':int(a[2]),'starttoken':a[19]}
 except FileNotFoundError:return None
def group(pgid):
 out=[]
 for p in pathlib.Path('/proc').iterdir():
  if p.name.isdigit():
   x=proc(int(p.name))
   if x and x['pgid']==pgid:out.append(x)
 return out
def resources():return {'identity':proc(os.getpid()),'fds':len(list(pathlib.Path('/proc/self/fd').iterdir())),'threads':len(list(pathlib.Path('/proc/self/task').iterdir()))}
def execute(path):
 plan=json.loads(path.read_text());assert plan['runner_sha256']==sha(__file__);assert read(['git','rev-parse','HEAD'])==plan['base'];assert sources()==plan['sources']
 for p,v in plan['inherited'].items():assert sha(p)==v['sha256'],p
 for key in ['reused_objects','reused_dependency_hashes','reused_d_files']:
  for p,h in plan.get(key,{}).items():assert sha(p)==h,('continuation pin changed',p)
 prior=plan.get('continuation',{});assert not prior or sha(prior['prior_evidence'])==prior['prior_evidence_sha256']
 out=CACHE/('normal-'+stamp());out.mkdir();e={'state':'STARTING','plan':str(path),'plan_sha256':sha(path),'runner_sha256':sha(__file__),'outdir':str(out),'commands':[],'sources_before':sources(),'parent_before':resources()};end=time.monotonic()+plan['timeouts']['global_seconds']
 def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
 def render(v):return str(v).replace('{OUT}',str(out))
 def run(label,args,cwd,timeout,allow_failure=False):
  argv=[render(v) for v in args];e['state']=label;save();start=time.monotonic()
  with (out/(label+'.log')).open('w') as log:
   p=subprocess.Popen(argv,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);entry={'label':label,'argv':argv,'cwd':str(cwd),'identity':proc(p.pid),'stdout':str(out/(label+'.log'))};e['commands'].append(entry);save();print(json.dumps({'phase':label,'pid':p.pid,'outdir':str(out)}),flush=True)
   try:rc=p.wait(timeout=max(.1,min(timeout,end-time.monotonic())))
   except subprocess.TimeoutExpired:
    # Watchdog termination is confined to this directly owned native group;
    # it is cleanup, never runtime service fault injection.
    entry['watchdog_timeout']=True
    def owned_signal(sig):
     current=proc(p.pid)
     if current is None:
      entry['watchdog_leader_gone']=True;return False
     assert entry['identity'] is not None and current['starttoken']==entry['identity']['starttoken'],('watchdog PID birth changed',p.pid)
     try:pgid=os.getpgid(p.pid)
     except ProcessLookupError:
      entry['watchdog_leader_gone']=True;return False
     assert current['pgid']==p.pid and pgid==p.pid,('watchdog group ownership changed',p.pid,pgid)
     entry.setdefault('watchdog_signals',[]).append({'signal':int(sig),'identity':current});save();os.killpg(p.pid,sig);return True
    owned_signal(signal.SIGTERM)
    try:p.wait(timeout=5)
    except subprocess.TimeoutExpired:owned_signal(signal.SIGKILL);p.wait(timeout=5)
    raise
   finally:
    entry.update(rc=p.returncode,seconds=time.monotonic()-start,pid_gone=proc(p.pid) is None,remaining_group=group(p.pid));save()
  assert not entry['remaining_group'],(label,entry['remaining_group'])
  if not allow_failure:assert rc==0,(label,rc)
  return rc
 try:
  e['reused_objects']=plan.get('reused_objects',{});e['reused_header_users']=plan.get('reused_header_users',{});e['continuation']=plan.get('continuation',{});e['header_users_from_actual_d']={};e['dependency_hashes']={};e['objects']={}
  for c in plan['compiles']:
   run('compile-'+pathlib.Path(c['source']).stem,c['argv'],c['cwd'],plan['timeouts']['compile_seconds']);obj=pathlib.Path(render(c['object']));e['objects'][str(obj)]=sha(obj);deps=pathlib.Path(str(obj)+'.d').read_text().replace('\\\n',' ');names=shlex.split(deps.split(':',1)[1]);header=str(ROOT/'services/lobby/include/lobby/LobbyAuthority.h');assert header in names,(c['source'],'new header not used');e['header_users_from_actual_d'][c['source']]=header;e['dependency_hashes'].update({p:sha(p) for p in names})
  e['archives']={}
  for a in plan['archives']:
   target=render(a['path']);objects=[str(out/name) for name in a['members']];run('archive-'+pathlib.Path(target).stem,['ar','qc',target,*objects],out,15);run('index-'+pathlib.Path(target).stem,['ranlib',target],out,15);actual=members(target);assert [x['member'] for x in actual]==a['members'];e['archives'][target]={'sha256':sha(target),'members':actual}
  e['binaries']={}
  for l in plan['links']:
   run('link-'+l['label'],l['argv'],l['cwd'],plan['timeouts']['link_seconds']);q=render(l['binary']);e['binaries'][q]=sha(q)
  e['test_results']={}
  for l in plan['links']:
   label=l['label'];binary=render(l['binary']);run('inventory-'+label,[binary,'--gtest_list_tests'],out,15);suite='';names=[]
   for line in (out/('inventory-'+label+'.log')).read_text().splitlines():
    if line and not line.startswith(' ') and line.endswith('.'):suite=line.strip()
    elif line.startswith('  ') and suite:names.append(suite+line.strip().split(' #')[0])
   assert sorted(names)==sorted(plan['inventories'][label])
   xml=out/(label+'.xml');rc=run('run-'+label,[binary,'--gtest_output=xml:'+str(xml)],out,plan['timeouts']['suite_seconds'],allow_failure=True);r=ET.parse(xml).getroot();cases=r.findall('.//testcase');result={'tests':int(r.attrib['tests']),'failures':int(r.attrib['failures']),'errors':int(r.attrib.get('errors',0)),'disabled':int(r.attrib.get('disabled',0)),'skipped':sum(c.find('skipped') is not None for c in cases),'names':[c.attrib['classname']+'.'+c.attrib['name'] for c in cases]};e['test_results'][label]=result;assert rc==0 and result['tests']==len(names) and result['failures']==result['errors']==result['disabled']==result['skipped']==0;assert sorted(result['names'])==sorted(names)
  union=[n for v in e['test_results'].values() for n in v['names']];assert len(union)==len(set(union))==145;e['union_unique']=145;e['state']='ORDINARY_145_PASS'
 except BaseException:e['state']='FAILED_PRESERVED';e['traceback']=traceback.format_exc()
 finally:
  e['reused_objects_stable']=all(sha(p)==h for p,h in plan.get('reused_objects',{}).items());e['reused_dependencies_stable']=all(sha(p)==h for p,h in plan.get('reused_dependency_hashes',{}).items());e['reused_d_files_stable']=all(sha(p)==h for p,h in plan.get('reused_d_files',{}).items());e['sources_after']=sources();e['sources_stable']=e['sources_before']==e['sources_after'];e['head_after']=read(['git','rev-parse','HEAD']);e['dependencies_stable']=all(sha(p)==h for p,h in e.get('dependency_hashes',{}).items());e['inherited_stable']=all(sha(p)==v['sha256'] for p,v in plan['inherited'].items());e['objects_stable']=all(sha(p)==h for p,h in e.get('objects',{}).items());e['archives_stable']=all(sha(p)==v['sha256'] for p,v in e.get('archives',{}).items());e['binaries_stable']=all(sha(p)==h for p,h in e.get('binaries',{}).items());e['parent_after']=resources();e['parent_fds_stable']=e['parent_before']['fds']==e['parent_after']['fds'];e['parent_threads_stable']=e['parent_before']['threads']==e['parent_after']['threads'];e['all_children_gone']=all(x.get('pid_gone') and not x.get('remaining_group') for x in e['commands']);save();print(json.dumps({'state':e['state'],'evidence':str(out/'evidence.json'),'all_children_gone':e['all_children_gone']}),flush=True)
 assert e['state']=='ORDINARY_145_PASS'
 assert all(e[k] for k in ['sources_stable','dependencies_stable','inherited_stable','objects_stable','archives_stable','binaries_stable','reused_objects_stable','reused_dependencies_stable','reused_d_files_stable','parent_fds_stable','parent_threads_stable','all_children_gone']);assert e['head_after']==plan['base']

_original_prepare=prepare
def prepare():
 initial=_original_prepare();plan=json.loads(initial.read_text())
 previous=ROOT/'.cache/ingress-business-errors/normal-20261106-220929-338822-54645/evidence.json';prior=json.loads(previous.read_text());prior_plan=json.loads(pathlib.Path(prior['plan']).read_text())
 assert prior['state']=='FAILED_PRESERVED' and prior['all_children_gone']
 changed=[n for n,h in plan['sources'].items() if prior['sources_before'].get(n)!=h]
 assert changed==['tests/lobby/LobbyAuthorityTest.cpp'],changed
 assert plan['sources']['tests/lobby/LobbyAuthorityTest.cpp']=='ca487accb46db3161d1fb342dcda2e5ac67053763e5ac8182f665b30e24a89a2'
 assert plan['inherited']==prior_plan['inherited'],'inherited closure changed'
 testsrc=str(ROOT/'tests/lobby/LobbyAuthorityTest.cpp')
 deps={p:h for p,h in prior['dependency_hashes'].items() if p!=testsrc}
 for p,h in deps.items():assert sha(p)==h,('prior dependency changed',p)
 reused={p:h for p,h in prior['objects'].items() if not p.endswith('/LobbyAuthorityTest.cpp.o')};assert len(reused)==7
 header=str(ROOT/'services/lobby/include/lobby/LobbyAuthority.h');actual_users={};d_files={}
 for obj,h in reused.items():
  assert sha(obj)==h,('reused object changed',obj)
  dp=pathlib.Path(obj+'.d');names=shlex.split(dp.read_text().replace('\\\n',' ').split(':',1)[1]);assert header in names
  for dep in names:assert prior['dependency_hashes'][dep]==sha(dep),(obj,'dependency changed',dep)
  actual_users[obj]=header;d_files[str(dp)]=sha(dp)
 archive_paths={pathlib.Path(k).name:k for k in prior['archives']};assert len(archive_paths)==4
 replacements={a['path']:archive_paths[pathlib.Path(a['path']).name] for a in plan['archives']}
 for old,new in replacements.items():
  value=prior['archives'][new];assert sha(new)==value['sha256'];assert members(new)==value['members'];plan['inherited'][new]=value
 for l in plan['links']:
  for i,arg in enumerate(l['argv']):
   if arg in replacements:l['argv'][i]=replacements[arg]
   elif arg.startswith('{OUT}/') and arg.endswith('Test.cpp.o') and not arg.endswith('LobbyAuthorityTest.cpp.o'):
    obj=next(p for p in reused if pathlib.Path(p).name==pathlib.Path(arg).name);l['argv'][i]=obj
 plan['compiles']=[c for c in plan['compiles'] if c['source']=='tests/lobby/LobbyAuthorityTest.cpp'];assert len(plan['compiles'])==1
 plan['archives']=[];plan['continuation']={'prior_evidence':str(previous),'prior_evidence_sha256':sha(previous),'prior_failed_scope':'AH error-only fixture stale cross-case syncHeld and late callback rearm; originalpartiallogs/noXML/watchdogSIGTERM retained; Service/Co not run.','allowed_source_change':{'path':'tests/lobby/LobbyAuthorityTest.cpp','before':prior['sources_before']['tests/lobby/LobbyAuthorityTest.cpp'],'after':plan['sources']['tests/lobby/LobbyAuthorityTest.cpp'],'reason':'Root reviewed fixture-only reset syncHeld, weak arm lifetime guard, wait current warm completion AND current heldWAL; all business/Core/key/reopen assertions retained.'}}
 plan['reused_objects']=reused;plan['reused_dependency_hashes']=deps;plan['reused_d_files']=d_files;plan['reused_header_users']=actual_users
 plan['closure']={'inherited_archives':23,'inherited_archive_members':54,'fresh_archives':0,'fresh_archive_members':0,'fresh_translation_units':1,'reused_translation_units':7,'reused_private_archives':4,'fresh_header_callers':['LobbyAuthorityTest.cpp'],'reused_header_users_from_actual_d':actual_users,'proof':'All7object/4privatearchive/member/source/dependency hashes match terminal failed build; only testTU is rebuilt. Actual new header in all8 current or pinned .d files. Re-link all3 current component executables. Prior failed artifacts never mutated.'}
 plan['state']='SOURCE_ONLY_CONTINUATION_PLAN_NOT_RUN';path=CACHE/('continuation-plan-'+stamp()+'.json');path.write_text(json.dumps(plan,indent=2)+'\n');print(json.dumps({'continuation_plan':str(path),'sha256':sha(path),'runner_sha256':sha(__file__),'closure':plan['closure'],'inventories':{k:len(v) for k,v in plan['inventories'].items()}}));return path

if __name__=='__main__':
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--prepare',action='store_true');parser.add_argument('--execute',action='store_true');parser.add_argument('--plan',type=pathlib.Path);args=parser.parse_args();assert args.prepare != args.execute,'choose only --prepare or --execute --plan PATH'
 if args.prepare:prepare()
 else:assert args.plan is not None;execute(args.plan.resolve())

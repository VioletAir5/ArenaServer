#!/usr/bin/env python3
"""Prepare a pinned plan; native work requires an explicit --execute --plan PATH."""
import pathlib,subprocess,json,hashlib,shlex,os,time,datetime,signal,traceback,re,argparse,xml.etree.ElementTree as ET
ROOT=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-ingress-batch-lookup')
CAN=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
CACHE=ROOT/'.cache/ingress-batch-lookup'
HEAD='4b0901fe5a22f4502147c13145852443c8a3cd3e'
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
 freeze=json.loads((CACHE/'qa-source-freeze.json').read_text())
 for rel,h in freeze['production_sha256'].items():assert sha(ROOT/rel)==h
 baseline_manifest=CACHE/'baseline-source-manifest.json';bm=json.loads(baseline_manifest.read_text());assert bm['base']==HEAD
 assert sha(ROOT/'services/lobby/include/lobby/LobbyAuthority.h')==bm['files']['public_AH_header']['base_sha256']
 assert sha(ROOT/'tests/lobby/LobbyAuthorityTest.cpp')==freeze['test_sha256']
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
 assert [len(plan['inventories'][k]) for k,_,_ in SUITES]==[freeze['authority_count'],32,37]
 union=[n for v in plan['inventories'].values() for n in v];assert len(union)==len(set(union))==freeze['authority_count']+69
 plan['union_unique']=len(union)
 assert freeze['new_cases'] and len(set(freeze['new_cases']))==len(freeze['new_cases']) and set(freeze['new_cases'])<=set(plan['inventories']['AH'])
 assert len(freeze['new_cases'])==freeze['authority_count']-84
 assert set(freeze['witness_properties'])==set(freeze['new_cases'])
 plan['freeze']=freeze;plan['freeze_sha256']=sha(CACHE/'qa-source-freeze.json')
 baseline=CACHE/'baseline-4b';plan['baseline_pins']={v['cached']:v['sha256'] for k,v in bm['files'].items() if k!='public_AH_header'};plan['baseline_pins'][str(baseline_manifest)]=sha(baseline_manifest)
 for p,h in plan['baseline_pins'].items():assert sha(p)==h
 for name in ['LobbyAuthority.cpp','RoomIngress.cpp']:
  source=baseline/name;bc=json.loads(json.dumps(next(x for x in plan['compiles'] if x['source']=='services/lobby/src/'+name)))
  bc['source']='.cache/ingress-batch-lookup/baseline-4b/'+name;bc['object']='{OUT}/baseline-'+name+'.o';bc['argv']=[v.replace(str(ROOT/'services/lobby/src'/name),str(source)).replace('{OUT}/'+name+'.o',bc['object']) for v in bc['argv']];bc['argv'][1:1]=['-I'+str(baseline)];plan['compiles'].append(bc)
 plan['archives'].append({'path':'{OUT}/libauthority-baseline.a','members':['baseline-LobbyAuthority.cpp.o','baseline-RoomIngress.cpp.o']})
 bl=json.loads(json.dumps(next(x for x in plan['links'] if x['label']=='AH')));bl['label']='AHBaseline';bl['binary']='{OUT}/AHBaseline';bl['argv']=[{'{OUT}/libauthority.a':'{OUT}/libauthority-baseline.a','{OUT}/AH':'{OUT}/AHBaseline'}.get(v,v.replace('-Wl,-Map={OUT}/AH.map','-Wl,-Map={OUT}/AHBaseline.map')) for v in bl['argv']];plan['links'].insert(0,bl)
 plan['closure']={'inherited_archives':sum(p.endswith('.a') for p in plan['inherited']),'inherited_archive_members':sum(len(v['members']) for v in plan['inherited'].values()),'candidate_fresh_archives':4,'candidate_fresh_archive_members':5,'candidate_fresh_translation_units':8,'additional_old_source_differential_TU':2,'additional_old_source_differential_archive_members':2,'actual_build_translation_units':len(plan['compiles']),'fresh_header_callers':['LobbyAuthority.cpp','RoomIngress.cpp','LobbyService.cpp','RoomCoordinator.cpp','ReplayArchiver.cpp','LobbyAuthorityTest.cpp','LobbyServiceTest.cpp','RoomCoordinatorTest.cpp'],'actual_dependency_proof':'Each freshly generated .d must name the isolated LobbyAuthority.h; all such users in this link closure are fresh. No inherited archive contains these replaced members; LobbyService and AH archive construction use only the listed actual fresh members.'}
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
 for p,h in plan['baseline_pins'].items():assert sha(p)==h
 assert sha(CACHE/'qa-source-freeze.json')==plan['freeze_sha256']
 for p,v in plan['inherited'].items():assert sha(p)==v['sha256'],p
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
  e['private_header_users_from_actual_d']={};e['header_users_from_actual_d']={};e['dependency_hashes']={};e['objects']={}
  for c in plan['compiles']:
   run('compile-'+('baseline-' if '.cache/ingress-batch-lookup/baseline-4b/' in c['source'] else '')+pathlib.Path(c['source']).stem,c['argv'],c['cwd'],plan['timeouts']['compile_seconds']);obj=pathlib.Path(render(c['object']));e['objects'][str(obj)]=sha(obj);deps=pathlib.Path(str(obj)+'.d').read_text().replace('\\\n',' ');names=shlex.split(deps.split(':',1)[1]);header=str(ROOT/'services/lobby/include/lobby/LobbyAuthority.h');assert header in names,(c['source'],'new header not used');e['header_users_from_actual_d'][c['source']]=header;e['dependency_hashes'].update({p:sha(p) for p in names})
   if pathlib.Path(c['source']).name in ['LobbyAuthority.cpp','RoomIngress.cpp','LobbyService.cpp']:
    old_private='.cache/ingress-batch-lookup/baseline-4b/' in c['source'];expected=str(CACHE/'baseline-4b/RoomIngress.h') if old_private else str(ROOT/'services/lobby/src/RoomIngress.h');other=str(ROOT/'services/lobby/src/RoomIngress.h') if old_private else str(CACHE/'baseline-4b/RoomIngress.h');assert expected in names and other not in names,(c['source'],'private header mix',expected,other);e['private_header_users_from_actual_d'][c['source']]=expected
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
   assert sorted(names)==sorted(plan['inventories']['AH' if label=='AHBaseline' else label])
   if label=='AHBaseline':names=plan['freeze']['new_cases']
   xml=out/(label+'.xml');rc=run('run-'+label,[binary,'--gtest_output=xml:'+str(xml)]+(['--gtest_filter='+':'.join(names)] if label=='AHBaseline' else []),out,plan['timeouts']['suite_seconds'],allow_failure=True);r=ET.parse(xml).getroot();cases=r.findall('.//testcase');result={'tests':int(r.attrib['tests']),'failures':int(r.attrib['failures']),'errors':int(r.attrib.get('errors',0)),'disabled':int(r.attrib.get('disabled',0)),'skipped':sum(c.find('skipped') is not None for c in cases),'names':[c.attrib['classname']+'.'+c.attrib['name'] for c in cases]};e['test_results'][label]=result;assert rc==0 and result['tests']==len(names) and result['failures']==result['errors']==result['disabled']==result['skipped']==0;assert sorted(result['names'])==sorted(names)
  union=[n for k,v in e['test_results'].items() if k!='AHBaseline' for n in v['names']];assert len(union)==len(set(union))==plan['union_unique'];e['union_unique']=len(union)
  def witnesses(path):
   result={}
   for case in ET.parse(path).getroot().findall('.//testcase'):
    name=case.attrib['classname']+'.'+case.attrib['name']
    if name in plan['freeze']['new_cases']:
     values={}
     for prop in case.findall('./properties/property'):
      if prop.attrib['name'] in plan['freeze']['witness_properties'][name]:
       key=prop.attrib['name'];assert key not in values;value=prop.attrib['value'];assert re.fullmatch('[0-9a-fA-F]*',value) and len(value)%2==0;values[key]=bytes.fromhex(value)
     assert {'canonical_core_hex','canonical_meta_hex','canonical_journal_values_hex'}<=set(values)
     assert set(values)==set(plan['freeze']['witness_properties'][name])
     result[name]=values
   assert set(result)==set(plan['freeze']['new_cases']);return result
  old=witnesses(out/'AHBaseline.xml');new=witnesses(out/'AH.xml');e['actual_byte_comparison']={}
  for name in plan['freeze']['new_cases']:
   e['actual_byte_comparison'][name]={}
   assert set(old[name])==set(new[name]),(name,'property inventory mismatch')
   for key in old[name]:
    left,right=old[name][key],new[name][key];e['actual_byte_comparison'][name][key]={'old_bytes':len(left),'candidate_bytes':len(right),'old_sha256':hashlib.sha256(left).hexdigest(),'candidate_sha256':hashlib.sha256(right).hexdigest(),'equal':left==right};assert left==right,(name,key,'actual canonical bytes differ')
  e['baseline_new_case_count']=len(plan['freeze']['new_cases']);e['state']='ORDINARY_AND_OLD_SOURCE_DIFFERENTIAL_PASS'
 except BaseException:e['state']='FAILED_PRESERVED';e['traceback']=traceback.format_exc()
 finally:
  e['baseline_and_freeze_stable']=all(sha(p)==h for p,h in plan['baseline_pins'].items()) and sha(CACHE/'qa-source-freeze.json')==plan['freeze_sha256'];e['sources_after']=sources();e['sources_stable']=e['sources_before']==e['sources_after'];e['head_after']=read(['git','rev-parse','HEAD']);e['dependencies_stable']=all(sha(p)==h for p,h in e.get('dependency_hashes',{}).items());e['inherited_stable']=all(sha(p)==v['sha256'] for p,v in plan['inherited'].items());e['objects_stable']=all(sha(p)==h for p,h in e.get('objects',{}).items());e['archives_stable']=all(sha(p)==v['sha256'] for p,v in e.get('archives',{}).items());e['binaries_stable']=all(sha(p)==h for p,h in e.get('binaries',{}).items());e['parent_after']=resources();e['parent_fds_stable']=e['parent_before']['fds']==e['parent_after']['fds'];e['parent_threads_stable']=e['parent_before']['threads']==e['parent_after']['threads'];e['all_children_gone']=all(x.get('pid_gone') and not x.get('remaining_group') for x in e['commands']);save();print(json.dumps({'state':e['state'],'evidence':str(out/'evidence.json'),'all_children_gone':e['all_children_gone']}),flush=True)
 assert e['state']=='ORDINARY_AND_OLD_SOURCE_DIFFERENTIAL_PASS'
 assert all(e[k] for k in ['baseline_and_freeze_stable','sources_stable','dependencies_stable','inherited_stable','objects_stable','archives_stable','binaries_stable','parent_fds_stable','parent_threads_stable','all_children_gone']);assert e['head_after']==plan['base']
if __name__=='__main__':
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--prepare',action='store_true');parser.add_argument('--execute',action='store_true');parser.add_argument('--plan',type=pathlib.Path);args=parser.parse_args();assert args.prepare != args.execute,'choose only --prepare or --execute --plan PATH'
 if args.prepare:prepare()
 else:assert args.plan is not None;execute(args.plan.resolve())

#!/usr/bin/env python3
"""Prepare a pinned plan; native work requires an explicit --execute --plan PATH."""
import pathlib,subprocess,json,hashlib,shlex,os,time,datetime,signal,traceback,re,argparse,xml.etree.ElementTree as ET
ROOT=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-coordinator-submit-window')
CAN=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
CACHE=ROOT/'.cache/coordinator-submit-window'
HEAD='ee1ef5b19c94d7eaa0058d1145df98eff12c94db'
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
def cpp_tokens(text):
 return [m.group() for m in re.finditer(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|\w+|[^\s]',text) if not m.group().startswith(('//','/*'))]
def prepare():
 assert read(['git','rev-parse','HEAD'])==HEAD
 freeze_path=CACHE/'quota-source-freeze.json';freeze=json.loads(freeze_path.read_text());previous=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-ingress-batch-lookup/.cache/ingress-batch-lookup/normal-20261107-011211-935070-71703/evidence.json');prior=json.loads(previous.read_text());old=json.loads(pathlib.Path(prior['plan']).read_text());oldroot=pathlib.Path(old['root']);oldout=pathlib.Path(prior['outdir'])
 assert sha(previous)=='1ad46d26cf7dabb9a57ba7af38fe2aca52caad838b0019fa919cb223fbf3c2ce' and prior['state']=='ORDINARY_AND_OLD_SOURCE_DIFFERENTIAL_PASS' and prior['all_children_gone']
 current=sources();assert sorted(n for n,h in current.items() if prior['sources_before'].get(n)!=h)==sorted(freeze['source_sha256'])
 for rel,h in freeze['source_sha256'].items():assert current[rel]==h
 oldheader=CACHE/'quota-baseline-ee1-LobbyAuthority.h';oldsource=CACHE/'quota-baseline-ee1-LobbyAuthority.cpp';assert sha(oldheader)==prior['sources_before']['services/lobby/include/lobby/LobbyAuthority.h'] and sha(oldsource)==prior['sources_before']['services/lobby/src/LobbyAuthority.cpp']
 for oh,nh in [(oldheader,ROOT/'services/lobby/include/lobby/LobbyAuthority.h'),(CACHE/'baseline-ee1-RoomCoordinator.h',ROOT/'services/lobby/include/lobby/RoomCoordinator.h')]:assert cpp_tokens(oh.read_text())==cpp_tokens(nh.read_text())
 plan=json.loads(json.dumps(old));plan.update(state='SOURCE_ONLY_QUOTA_PLAN_NOT_RUN',base=HEAD,root=str(ROOT),runner=str(pathlib.Path(__file__).resolve()),runner_sha256=sha(__file__),sources=current,freeze=freeze,freeze_sha256=sha(freeze_path))
 for label,_,name in SUITES:
  names=[m.group(1)+'.'+m.group(2) for m in re.finditer(r'TEST(?:_F)?\(\s*(\w+)\s*,\s*(\w+)\s*\)',(ROOT/'tests/lobby'/name).read_text())];assert len(names)==len(set(names));plan['inventories'][label]=names
 assert [len(plan['inventories'][k]) for k,_,_ in SUITES]==[88,32,42];assert set(plan['inventories']['AH'])-set(old['inventories']['AH'])==set(freeze['baseline_cases']) and len(freeze['baseline_cases'])==1
 plan['union_unique']=162;assert len(set(n for ns in plan['inventories'].values() for n in ns))==162
 deps={};objects={};ds={};mapped={};users={}
 for name in ['LobbyAuthority.cpp.o','RoomIngress.cpp.o']:
  obj=str(oldout/name);objects[obj]=prior['objects'][obj];assert sha(obj)==objects[obj];dp=pathlib.Path(obj+'.d');ds[str(dp)]=sha(dp);names=shlex.split(dp.read_text().replace('\\\n',' ').split(':',1)[1]);users[obj]=[p for p in names if p.endswith(('/lobby/LobbyAuthority.h','/RoomIngress.h'))]
  for dep in names:
   expected=prior['dependency_hashes'][dep];assert sha(dep)==expected;deps[dep]=expected;path=pathlib.Path(dep)
   if path.is_relative_to(oldroot):
    rel=str(path.relative_to(oldroot));target=ROOT/rel
    if rel=='services/lobby/src/LobbyAuthority.cpp':assert expected==sha(oldsource);continue
    if rel=='services/lobby/include/lobby/LobbyAuthority.h':assert expected==sha(oldheader) and cpp_tokens(path.read_text())==cpp_tokens(target.read_text())
    else:assert sha(target)==expected,(obj,rel)
    mapped[str(target)]=sha(target)
 inherited=json.loads(json.dumps(old['inherited']));baseline_AR=str(oldout/'libauthority.a');value=prior['archives'][baseline_AR];assert sha(baseline_AR)==value['sha256'] and members(baseline_AR)==value['members'];assert {v['member']:v['sha256'] for v in value['members']}=={pathlib.Path(p).name:h for p,h in objects.items()};inherited[baseline_AR]=value
 for p,v in old['inherited'].items():assert sha(p)==v['sha256'] and (not p.endswith('.a') or members(p)==v['members'])
 plan['inherited']=inherited;plan['compiles']=[v for v in old['compiles'] if not v['source'].startswith('.cache/')];assert len(plan['compiles'])==8;actualusers=[]
 for comp in plan['compiles']:
  obj=oldout/pathlib.Path(comp['object']).name;names=shlex.split(pathlib.Path(str(obj)+'.d').read_text().replace('\\\n',' ').split(':',1)[1]);assert str(oldroot/'services/lobby/include/lobby/LobbyAuthority.h') in names;actualusers.append(comp['source']);comp['argv']=[v.replace(str(oldroot),str(ROOT)) for v in comp['argv']]
 plan['archives']=[v for v in old['archives'] if 'baseline' not in v['path']];assert len(plan['archives'])==4 and sum(len(v['members']) for v in plan['archives'])==5
 plan['links']=[v for v in old['links'] if v['label']!='AHBaseline'];bl=json.loads(json.dumps(next(v for v in plan['links'] if v['label']=='AH')));bl['label']='AHQuotaBaseline';bl['binary']='{OUT}/AHQuotaBaseline';bl['argv']=[{'{OUT}/AH':'{OUT}/AHQuotaBaseline','{OUT}/libauthority.a':baseline_AR}.get(v,v.replace('-Wl,-Map={OUT}/AH.map','-Wl,-Map={OUT}/AHQuotaBaseline.map')) for v in bl['argv']];plan['links'].insert(0,bl)
 proof=CACHE/'continuation5-20261107-030342-971750-82307';assert sha(proof/'evidence.json')=='505019f2d106db1c9bbbe1c5c11b5e473a0f8d491ead1b0bee464fd7a56d012b' and sha(proof/'post-audit.json')=='e1837074045165641867559fc15faab89853be90ce0658ef11312eec2affb39d';pe=json.loads((proof/'evidence.json').read_text());assert pe['state']=='CONTINUATION5_ORDINARY_PASS_RETAINED_OLD_EE1_RED'
 assert all(current[p]==pe['sources_before'][p] for p in ['services/lobby/src/RoomCoordinator.cpp','services/lobby/include/lobby/RoomCoordinator.h','tests/lobby/RoomCoordinatorTest.cpp'])
 first=CACHE/'normal-20261107-020710-068913-77187';assert sha(first/'evidence.json')=='b215433ea6758c6cd88b8950e97381ad01bd561df55908c76dcc0dd5b5d3e01d';pins={str(previous):sha(previous),str(pathlib.Path(prior['plan'])):sha(prior['plan']),str(oldheader):sha(oldheader),str(oldsource):sha(oldsource),str(CACHE/'baseline-ee1-RoomCoordinator.h'):sha(CACHE/'baseline-ee1-RoomCoordinator.h')}
 for path in [proof/'evidence.json',proof/'post-audit.json',proof/'Co.xml',first/'evidence.json',first/'CoBaseline.xml',first/'run-CoBaseline.log']:pins[str(path)]=sha(path)
 plan.update(reused_objects=objects,reused_dependency_pins=deps,reused_current_view_pins=mapped,reused_d_files=ds,reused_header_users=users,baseline_pins=pins)
 plan['scope']='Fresh8TU/4candidateAR5members/3candidateELF; real old-ee1 AH2member quota red1 extra. Current162 unique/163 actual executions; oldCo red historical only. No performance or services.'
 plan['closure']={'fresh_TUs':8,'actual_AH_header_users_all_fresh':actualusers,'fresh_AR':4,'fresh_AR_members':5,'fresh_links':4,'old_AH_baseline_reused_objects':2,'old_AH_baseline_AR_members':2,'inherited_other_AR':19,'inherited_other_members':49,'candidate_AR_union':23,'candidate_member_union':54,'physical_AR_union_with_oldAH':24,'physical_member_union_with_oldAH':56,'candidate_unique':162,'oldAH_red_extra':1,'actual_planned_executions':163,'oldCo_red':'Retained unchanged Co source/header/test proof; not rerun.'}
 path=CACHE/('quota-plan-'+stamp()+'.json');path.write_text(json.dumps(plan,indent=2)+'\n');print(json.dumps({'plan':str(path),'sha256':sha(path),'runner_sha256':sha(__file__),'closure':plan['closure']}));return path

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
 for key in ['baseline_pins','reused_objects','reused_dependency_pins','reused_current_view_pins','reused_d_files']:
  for p,h in plan[key].items():assert sha(p)==h,(key,p)
 assert sha(CACHE/'quota-source-freeze.json')==plan['freeze_sha256']
 for p,v in plan['inherited'].items():assert sha(p)==v['sha256'],p
 out=CACHE/('quota-normal-'+stamp());out.mkdir();e={'state':'STARTING','plan':str(path),'plan_sha256':sha(path),'runner_sha256':sha(__file__),'outdir':str(out),'commands':[],'sources_before':sources(),'parent_before':resources()};end=time.monotonic()+plan['timeouts']['global_seconds']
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
  e['reused_objects']=plan['reused_objects'];e['reused_header_users']=plan['reused_header_users'];e['fresh_Co_header_users_from_actual_d']={};e['private_header_users_from_actual_d']={};e['header_users_from_actual_d']={};e['dependency_hashes']={};e['objects']={}
  for c in plan['compiles']:
   run('compile-'+('baseline-' if '.cache/ingress-batch-lookup/baseline-4b/' in c['source'] else '')+pathlib.Path(c['source']).stem,c['argv'],c['cwd'],plan['timeouts']['compile_seconds']);obj=pathlib.Path(render(c['object']));e['objects'][str(obj)]=sha(obj);deps=pathlib.Path(str(obj)+'.d').read_text().replace('\\\n',' ');names=shlex.split(deps.split(':',1)[1]);header=str(ROOT/'services/lobby/include/lobby/LobbyAuthority.h');assert header in names,(c['source'],'new header not used');e['header_users_from_actual_d'][c['source']]=header;e['dependency_hashes'].update({p:sha(p) for p in names})
   coordinator_header=str(ROOT/'services/lobby/include/lobby/RoomCoordinator.h')
   if c['source'] in ['services/lobby/src/LobbyService.cpp','services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp']:
    assert coordinator_header in names;e['fresh_Co_header_users_from_actual_d'][c['source']]=coordinator_header
   if c['source'] in ['services/lobby/src/LobbyAuthority.cpp','services/lobby/src/RoomIngress.cpp','services/lobby/src/LobbyService.cpp']:
    private_header=str(ROOT/'services/lobby/src/RoomIngress.h');assert private_header in names;e['private_header_users_from_actual_d'][c['source']]=private_header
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
   assert sorted(names)==sorted(plan['inventories']['AH' if label=='AHQuotaBaseline' else label])
   if label=='AHQuotaBaseline':names=plan['freeze']['baseline_cases']
   xml=out/(label+'.xml');rc=run('run-'+label,[binary,'--gtest_output=xml:'+str(xml)]+(['--gtest_filter='+':'.join(names)] if label=='AHQuotaBaseline' else []),out,plan['timeouts']['suite_seconds'],allow_failure=True);r=ET.parse(xml).getroot();cases=r.findall('.//testcase');result={'tests':int(r.attrib['tests']),'failures':int(r.attrib['failures']),'errors':int(r.attrib.get('errors',0)),'disabled':int(r.attrib.get('disabled',0)),'skipped':sum(c.find('skipped') is not None for c in cases),'names':[c.attrib['classname']+'.'+c.attrib['name'] for c in cases]};e['test_results'][label]=result;assert result['tests']==len(names) and sorted(result['names'])==sorted(names) and result['errors']==result['disabled']==result['skipped']==0
   if label=='AHQuotaBaseline':
    text='\n'.join(node.attrib.get('message','')+' '+(node.text or '') for node in r.findall('.//failure'));assert rc==1 and result['failures']==1 and all(needle in text for needle in plan['freeze']['baseline_failure_needles']),('oldAH quota case failed at unexpected boundary',rc,text);props={p.attrib['name']:p.attrib.get('value') for p in r.findall('.//property')};assert props.get('generic_admitted_at_capacity')=='2' and props.get('two_real_apply_publications_admitted')=='1' and props.get('real_archive_publisher_admitted_after_two_apply')=='0',props;e['old_AH_quota_red_confirmed']=True;e['old_expected_failure_text']=text;e['old_quota_properties']=props
   else:
    assert rc==0 and result['failures']==0
    if label=='AH':
     target=[c for c in cases if c.attrib['classname']+'.'+c.attrib['name'] in plan['freeze']['baseline_cases']];assert len(target)==1;props={p.attrib['name']:p.attrib.get('value') for p in target[0].findall('.//property')};assert props.get('generic_admitted_at_capacity')=='1' and props.get('two_real_apply_publications_admitted')=='1' and props.get('real_archive_publisher_admitted_after_two_apply')=='1',props;e['candidate_quota_properties']=props
    if label=='Co':
     target=[c for c in cases if c.attrib['classname']+'.'+c.attrib['name']==plan['freeze']['co_window_case']];assert len(target)==1;props={p.attrib['name']:p.attrib.get('value') for p in target[0].findall('.//property')};assert props.get('two_submissions_before_first_wal_ack')=='1';packed=[c for c in cases if c.attrib['name']=='TwoFullB64SubmissionsShareOneAuthorityTransaction'];assert len(packed)==1;w={p.attrib['name']:p.attrib.get('value') for p in packed[0].findall('.//property')};expected={'packed_apply_actions':'128','coordinator_batch_limit':'64','authority_revision_delta_for_128_apply':'1','warmup_apply_callbacks':'128','measured_rejected_delta':'0','measured_apply_callback_delta':'128','measured_image_logical_delta':'1','measured_owner_activation_delta':'0','measured_proxy_execute_OK_replies_delta':'128','measured_proxy_stage_parsed_requests_delta':'0','measured_proxy_activate_parsed_requests_delta':'0'};assert all(w.get(k)==v for k,v in expected.items()),w;assert int(w['warmup_rejected_unknown_origin'])==int(w['measured_rejected']);e['B64_warm_measurement_witness']=w
  union=[n for k,v in e['test_results'].items() if k!='AHQuotaBaseline' for n in v['names']];assert len(union)==len(set(union))==plan['union_unique'];e['union_unique']=len(union);assert e['old_AH_quota_red_confirmed'];e['state']='QUOTA_FULL_ORDINARY_PASS_OLD_AH_RED_CONFIRMED'
 except BaseException:e['state']='FAILED_PRESERVED';e['traceback']=traceback.format_exc()
 finally:
  e['reuse_pins_stable']=all(sha(p)==h for key in ['reused_objects','reused_dependency_pins','reused_current_view_pins','reused_d_files'] for p,h in plan[key].items());e['baseline_and_freeze_stable']=all(sha(p)==h for p,h in plan['baseline_pins'].items()) and sha(CACHE/'quota-source-freeze.json')==plan['freeze_sha256'];e['sources_after']=sources();e['sources_stable']=e['sources_before']==e['sources_after'];e['head_after']=read(['git','rev-parse','HEAD']);e['dependencies_stable']=all(sha(p)==h for p,h in e.get('dependency_hashes',{}).items());e['inherited_stable']=all(sha(p)==v['sha256'] for p,v in plan['inherited'].items());e['objects_stable']=all(sha(p)==h for p,h in e.get('objects',{}).items());e['archives_stable']=all(sha(p)==v['sha256'] for p,v in e.get('archives',{}).items());e['binaries_stable']=all(sha(p)==h for p,h in e.get('binaries',{}).items());e['parent_after']=resources();e['parent_fds_stable']=e['parent_before']['fds']==e['parent_after']['fds'];e['parent_threads_stable']=e['parent_before']['threads']==e['parent_after']['threads'];e['all_children_gone']=all(x.get('pid_gone') and not x.get('remaining_group') for x in e['commands']);save();print(json.dumps({'state':e['state'],'evidence':str(out/'evidence.json'),'all_children_gone':e['all_children_gone']}),flush=True)
 assert e['state']=='QUOTA_FULL_ORDINARY_PASS_OLD_AH_RED_CONFIRMED'
 assert all(e[k] for k in ['reuse_pins_stable','baseline_and_freeze_stable','sources_stable','dependencies_stable','inherited_stable','objects_stable','archives_stable','binaries_stable','parent_fds_stable','parent_threads_stable','all_children_gone']);assert e['head_after']==plan['base']
if __name__=='__main__':
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--prepare',action='store_true');parser.add_argument('--execute',action='store_true');parser.add_argument('--plan',type=pathlib.Path);args=parser.parse_args();assert args.prepare != args.execute,'choose only --prepare or --execute --plan PATH'
 if args.prepare:prepare()
 else:assert args.plan is not None;execute(args.plan.resolve())

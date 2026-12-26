#!/usr/bin/env python3
"""Prepare a pinned plan; native work requires an explicit --execute --plan PATH."""
import pathlib,subprocess,json,hashlib,shlex,os,time,datetime,signal,traceback,re,argparse,xml.etree.ElementTree as ET
ROOT=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-ingress-qos')
CAN=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
CACHE=ROOT/'.cache/ingress-qos'
HEAD='0e7eed9cc69af4e72fd6d485d6dc35d5cd61507f'
REF=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-registry-restore-index-reuse/.cache/registry-restore-validation/continuation-20261106-182959/evidence.json')
PROD={'authority':['LobbyAuthority.cpp','RoomIngress.cpp'],'service':['LobbyService.cpp'],'coordinator':['RoomCoordinator.cpp'],'archiver':['ReplayArchiver.cpp']}
SUITES=[('AH','arena_lobby_authority_tests','LobbyAuthorityTest.cpp'),('Service','arena_lobby_service_tests','LobbyServiceTest.cpp'),('Co','arena_lobby_room_coordinator_tests','RoomCoordinatorTest.cpp')]
def sha(p):return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def stamp():return datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')+'-'+str(os.getpid())
def read(cmd,cwd=ROOT):return subprocess.check_output(cmd,cwd=cwd,text=True).strip()
def sources():
 names=read(['git','ls-files','-z']).split('\0');names+=['services/lobby/src/RoomIngress.h','services/lobby/src/RoomIngress.cpp','services/lobby/src/IngressQos.h']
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
 freeze_path=CACHE/'source-freeze.json';freeze=json.loads(freeze_path.read_text());ref=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-coordinator-submit-window/.cache/coordinator-submit-window');good=ref/'quota-reopen-20261107-033700-012397-85600';ge=json.loads((good/'evidence.json').read_text());ga=good/'post-audit.json';assert sha(good/'evidence.json')=='f9a09aacc9b847ebcc5d408a74f26d9f8d2728d243e8264f1757ed28c76ee898' and sha(ga)=='5699e610dcfe86d893db3ee1c980756972b3b56e9aa431a531a54b3b2cb36704';assert ge['state']=='QUOTA_FOCUSED_REOPEN_PASS_OLD_AH_RED_CONFIRMED' and json.loads(ga.read_text())['candidate_unique_pass_including_retained']==162
 current=sources();assert sorted(n for n,h in current.items() if ge['sources_before'].get(n)!=h)==sorted(freeze['source_sha256'])
 for rel,h in freeze['source_sha256'].items():assert current[rel]==h
 oldheader=CACHE/'baseline-0e7-source/services/lobby/include/lobby/LobbyAuthority.h';newheader=ROOT/'services/lobby/include/lobby/LobbyAuthority.h';normalized=newheader.read_text()
 for name in ['ingressQosRejected','ingressQosActivated']:
  declaration='std::uint64_t '+name+'{0};';assert normalized.count(declaration)==1;normalized=normalized.replace(declaration,'',1)
 assert cpp_tokens(oldheader.read_text())==cpp_tokens(normalized),'other public declarations/layout changed'
 baseline=CACHE/'baseline-current-stats-abi/BaselineLobbyAuthority.cpp';assert sha(baseline)==ge['sources_before']['services/lobby/src/LobbyAuthority.cpp']=='f112fe4c5109120581d7369e0e2d6ce8340c28020bc58bf3e73eb165625158f3';assert not (baseline.parent/'RoomIngress.h').exists();assert sha(ROOT/'services/lobby/src/RoomIngress.h')==ge['sources_before']['services/lobby/src/RoomIngress.h']
 full=ref/'quota-normal-20261107-031735-871872-83119';fe=json.loads((full/'evidence.json').read_text());assert sha(full/'evidence.json')=='25f707f0ea08945e35d79f1e6f2f2b488ce3e8f170e15e7b914d4dad27460278';old=json.loads(pathlib.Path(fe['plan']).read_text());oldroot=pathlib.Path(old['root'])
 plan=json.loads(json.dumps(old));plan.update(state='SOURCE_ONLY_QOS_PLAN_NOT_RUN',base=HEAD,root=str(ROOT),runner=str(pathlib.Path(__file__).resolve()),runner_sha256=sha(__file__),sources=current,freeze=freeze,freeze_sha256=sha(freeze_path))
 for label,_,name in SUITES:
  names=[m.group(1)+'.'+m.group(2) for m in re.finditer(r'TEST(?:_F)?\(\s*(\w+)\s*,\s*(\w+)\s*\)',(ROOT/'tests/lobby'/name).read_text())];assert len(names)==len(set(names));plan['inventories'][label]=names
 assert [len(plan['inventories'][k]) for k,_,_ in SUITES]==[95,32,42];gp=json.loads(pathlib.Path(ge['plan']).read_text());assert set(plan['inventories']['AH'])-set(gp['inventories']['AH'])==set(freeze['new_AH_cases']) and len(freeze['new_AH_cases'])==7;assert len(freeze['baseline_cases'])==1 and set(freeze['baseline_cases'])<=set(freeze['new_AH_cases']);plan['union_unique']=169;assert len(set(n for ns in plan['inventories'].values() for n in ns))==169
 inherited={path:value for path,value in old['inherited'].items() if pathlib.Path(path).name!='libauthority.a'};assert sum(path.endswith('.a') for path in inherited)==19 and sum(len(v.get('members',[])) for path,v in inherited.items() if path.endswith('.a'))==49
 for path,value in inherited.items():assert sha(path)==value['sha256'] and (not path.endswith('.a') or members(path)==value['members'])
 plan['inherited']=inherited;plan['compiles']=json.loads(json.dumps(old['compiles']));assert len(plan['compiles'])==8;old_users=[]
 for unit in plan['compiles']:
  obj=full/pathlib.Path(unit['object']).name;ds=shlex.split(pathlib.Path(str(obj)+'.d').read_text().replace('\\\n',' ').split(':',1)[1]);assert str(oldroot/'services/lobby/include/lobby/LobbyAuthority.h') in ds;old_users.append(unit['source']);unit['argv']=[arg.replace(str(oldroot),str(ROOT)) for arg in unit['argv']]
 old_unit=json.loads(json.dumps(next(v for v in plan['compiles'] if v['source']=='services/lobby/src/LobbyAuthority.cpp')));old_unit['source']=str(baseline.relative_to(ROOT));old_unit['object']='{OUT}/BaselineLobbyAuthority.cpp.o';old_unit['baseline_current_Stats_ABI']=True;old_unit['argv']=[arg.replace(str(ROOT/'services/lobby/src/LobbyAuthority.cpp'),str(baseline)).replace('{OUT}/LobbyAuthority.cpp.o','{OUT}/BaselineLobbyAuthority.cpp.o') for arg in old_unit['argv']];plan['compiles'].append(old_unit)
 plan['archives']=json.loads(json.dumps(old['archives']));assert len(plan['archives'])==4;plan['archives'].append({'path':'{OUT}/libbaseline-authority.a','members':['BaselineLobbyAuthority.cpp.o','RoomIngress.cpp.o']});assert len(plan['archives'])==5 and sum(len(v['members']) for v in plan['archives'])==7
 plan['links']=[v for v in old['links'] if v['label']!='AHQuotaBaseline'];assert len(plan['links'])==3;link=json.loads(json.dumps(next(v for v in plan['links'] if v['label']=='AH')));link['label']='AHSourceBaseline';link['binary']='{OUT}/AHSourceBaseline';link['argv']=[{'{OUT}/AH':'{OUT}/AHSourceBaseline','{OUT}/libauthority.a':'{OUT}/libbaseline-authority.a'}.get(arg,arg.replace('-Wl,-Map={OUT}/AH.map','-Wl,-Map={OUT}/AHSourceBaseline.map')) for arg in link['argv']];plan['links'].insert(0,link)
 pins={str(good/'evidence.json'):sha(good/'evidence.json'),str(ga):sha(ga),str(pathlib.Path(ge['plan'])):sha(pathlib.Path(ge['plan'])),str(full/'evidence.json'):sha(full/'evidence.json'),str(pathlib.Path(fe['plan'])):sha(pathlib.Path(fe['plan'])),str(baseline):sha(baseline),str(oldheader):sha(oldheader)}
 for label in ['AH','Service','Co']:path=good/(label+'.xml');pins[str(path)]=sha(path)
 plan.update(reused_objects={},reused_dependency_pins={},reused_current_view_pins={},reused_d_files={},reused_header_users={},baseline_pins=pins)
 plan['scope']='All candidate169 ordinary fresh-header run plus exactly1 public red from BASELINE_0E7_SOURCE_REBUILT_CURRENT_STATS_ABI. No old95/162 pass reuse; private policy cases in newTest are not claimed old-policy baseline. No perf/new sanitizer/business.'
 plan['baseline_mode']='BASELINE_0E7_SOURCE_REBUILT_CURRENT_STATS_ABI';plan['closure']={'candidate_fresh_TUs':8,'baseline_fresh_old_source_current_ABI_TUs':1,'fresh_TUs':9,'actual_old_AH_header_users_all_fresh':old_users,'fresh_AR':5,'fresh_AR_members':7,'candidate_private_AR':4,'candidate_private_AR_members':5,'fresh_links':4,'inherited_AR':19,'inherited_members':49,'candidate_AR_union':23,'candidate_member_union':54,'physical_AR_union_with_baseline':24,'physical_member_union_with_baseline':56,'candidate_unique':169,'baseline_public_red_extra':1,'actual_planned_executions':170,'public_header_delta':'Exactly two uint64 Stats defaultzero fields; all other tokens equal old0e7.','baseline_private_Ingress_header':'Must resolve newtree currentRoomIngress.h and currentAH.h; no oldquotedheader allowed.','private_Admission_header_users':'CandidateAH.cpp and AHTest only; no new TU/CMake.'}
 path=CACHE/('plan-'+stamp()+'.json');path.write_text(json.dumps(plan,indent=2)+'\n');print(json.dumps({'plan':str(path),'sha256':sha(path),'runner_sha256':sha(__file__),'inventories':{k:len(v) for k,v in plan['inventories'].items()},'closure':plan['closure']}));return path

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
 assert sha(CACHE/'source-freeze.json')==plan['freeze_sha256']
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
  e['reused_objects']=plan['reused_objects'];e['reused_header_users']=plan['reused_header_users'];e['fresh_Co_header_users_from_actual_d']={};e['private_header_users_from_actual_d']={};e['header_users_from_actual_d']={};e['dependency_hashes']={};e['objects']={}
  for c in plan['compiles']:
   run('compile-'+('baseline-' if '.cache/ingress-batch-lookup/baseline-4b/' in c['source'] else '')+pathlib.Path(c['source']).stem,c['argv'],c['cwd'],plan['timeouts']['compile_seconds']);obj=pathlib.Path(render(c['object']));e['objects'][str(obj)]=sha(obj);deps=pathlib.Path(str(obj)+'.d').read_text().replace('\\\n',' ');names=shlex.split(deps.split(':',1)[1]);header=str(ROOT/'services/lobby/include/lobby/LobbyAuthority.h');assert header in names,(c['source'],'new header not used');e['header_users_from_actual_d'][c['source']]=header;e['dependency_hashes'].update({p:sha(p) for p in names})
   coordinator_header=str(ROOT/'services/lobby/include/lobby/RoomCoordinator.h')
   if c['source'] in ['services/lobby/src/LobbyService.cpp','services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp']:
    assert coordinator_header in names;e['fresh_Co_header_users_from_actual_d'][c['source']]=coordinator_header
   if c['source'] in ['services/lobby/src/LobbyAuthority.cpp','services/lobby/src/RoomIngress.cpp','services/lobby/src/LobbyService.cpp'] or c.get('baseline_current_Stats_ABI'):
    private_header=str(ROOT/'services/lobby/src/RoomIngress.h');assert private_header in names;e['private_header_users_from_actual_d'][c['source']]=private_header
   assert all(path==header for path in names if path.endswith('/lobby/LobbyAuthority.h')),'old public AH header mixed into new ABI'
   assert all(path==str(ROOT/'services/lobby/src/RoomIngress.h') for path in names if path.endswith('/RoomIngress.h')),'old quoted private Ingress header mixed'
   qos_header=str(ROOT/'services/lobby/src/IngressQos.h')
   if c['source'] in ['services/lobby/src/LobbyAuthority.cpp','tests/lobby/LobbyAuthorityTest.cpp']:assert qos_header in names;e.setdefault('qos_private_header_users_from_actual_d',{})[c['source']]=qos_header
   if c.get('baseline_current_Stats_ABI'):assert qos_header not in names;e['baseline_actual_header_proof']={'publicAH':header,'privateIngress':str(ROOT/'services/lobby/src/RoomIngress.h'),'privateQoS_not_in_old_production':True,'mode':'BASELINE_0E7_SOURCE_REBUILT_CURRENT_STATS_ABI'}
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
   assert sorted(names)==sorted(plan['inventories']['AH' if label=='AHSourceBaseline' else label])
   if label=='AHSourceBaseline':names=plan['freeze']['baseline_cases']
   xml=out/(label+'.xml');rc=run('run-'+label,[binary,'--gtest_output=xml:'+str(xml)]+(['--gtest_filter='+':'.join(names)] if label=='AHSourceBaseline' else []),out,plan['timeouts']['suite_seconds'],allow_failure=True);r=ET.parse(xml).getroot();cases=r.findall('.//testcase');result={'tests':int(r.attrib['tests']),'failures':int(r.attrib['failures']),'errors':int(r.attrib.get('errors',0)),'disabled':int(r.attrib.get('disabled',0)),'skipped':sum(c.find('skipped') is not None for c in cases),'names':[c.attrib['classname']+'.'+c.attrib['name'] for c in cases]};e['test_results'][label]=result;assert result['tests']==len(names) and sorted(result['names'])==sorted(names) and result['errors']==result['disabled']==result['skipped']==0
   if label=='AHSourceBaseline':
    text='\n'.join(node.attrib.get('message','')+' '+(node.text or '') for node in r.findall('.//failure'));assert rc==1 and result['failures']==1 and all(needle in text for needle in plan['freeze']['baseline_failure_needles']),('old-source public QoS case failed at unexpected boundary',rc,text);props={p.attrib['name']:p.attrib.get('value') for p in r.findall('.//property')};assert props.get('global_pressure_hot_qos_activated')=='0' and props.get('global_pressure_hot_qos_rejected')=='0',props;e['old_source_qos_red_confirmed']=True;e['old_expected_failure_text']=text;e['old_source_qos_properties']=props
   else:
    assert rc==0 and result['failures']==0
    if label=='AH':
     target=[c for c in cases if c.attrib['classname']+'.'+c.attrib['name'] in plan['freeze']['baseline_cases']];assert len(target)==1;props={p.attrib['name']:p.attrib.get('value') for p in target[0].findall('.//property')};assert props.get('global_pressure_hot_qos_activated')=='1' and props.get('global_pressure_hot_qos_rejected')=='1',props;e['candidate_qos_properties']=props
    if label=='Co':
     target=[c for c in cases if c.attrib['classname']+'.'+c.attrib['name']==plan['freeze']['co_window_case']];assert len(target)==1;props={p.attrib['name']:p.attrib.get('value') for p in target[0].findall('.//property')};assert props.get('two_submissions_before_first_wal_ack')=='1';packed=[c for c in cases if c.attrib['name']=='TwoFullB64SubmissionsShareOneAuthorityTransaction'];assert len(packed)==1;w={p.attrib['name']:p.attrib.get('value') for p in packed[0].findall('.//property')};expected={'packed_apply_actions':'128','coordinator_batch_limit':'64','authority_revision_delta_for_128_apply':'1','warmup_apply_callbacks':'128','measured_rejected_delta':'0','measured_apply_callback_delta':'128','measured_image_logical_delta':'1','measured_owner_activation_delta':'0','measured_proxy_execute_OK_replies_delta':'128','measured_proxy_stage_parsed_requests_delta':'0','measured_proxy_activate_parsed_requests_delta':'0'};assert all(w.get(k)==v for k,v in expected.items()),w;assert int(w['warmup_rejected_unknown_origin'])==int(w['measured_rejected']);e['B64_warm_measurement_witness']=w
  union=[n for k,v in e['test_results'].items() if k!='AHSourceBaseline' for n in v['names']];assert len(union)==len(set(union))==plan['union_unique'];e['union_unique']=len(union);assert e['old_source_qos_red_confirmed'];e['state']='QOS_ORDINARY169_PASS_REBUILT_OLD_SOURCE_PUBLIC_RED_CONFIRMED'
 except BaseException:e['state']='FAILED_PRESERVED';e['traceback']=traceback.format_exc()
 finally:
  e['reuse_pins_stable']=all(sha(p)==h for key in ['reused_objects','reused_dependency_pins','reused_current_view_pins','reused_d_files'] for p,h in plan[key].items());e['baseline_and_freeze_stable']=all(sha(p)==h for p,h in plan['baseline_pins'].items()) and sha(CACHE/'source-freeze.json')==plan['freeze_sha256'];e['sources_after']=sources();e['sources_stable']=e['sources_before']==e['sources_after'];e['head_after']=read(['git','rev-parse','HEAD']);e['dependencies_stable']=all(sha(p)==h for p,h in e.get('dependency_hashes',{}).items());e['inherited_stable']=all(sha(p)==v['sha256'] for p,v in plan['inherited'].items());e['objects_stable']=all(sha(p)==h for p,h in e.get('objects',{}).items());e['archives_stable']=all(sha(p)==v['sha256'] for p,v in e.get('archives',{}).items());e['binaries_stable']=all(sha(p)==h for p,h in e.get('binaries',{}).items());e['parent_after']=resources();e['parent_fds_stable']=e['parent_before']['fds']==e['parent_after']['fds'];e['parent_threads_stable']=e['parent_before']['threads']==e['parent_after']['threads'];e['all_children_gone']=all(x.get('pid_gone') and not x.get('remaining_group') for x in e['commands']);save();print(json.dumps({'state':e['state'],'evidence':str(out/'evidence.json'),'all_children_gone':e['all_children_gone']}),flush=True)
 assert e['state']=='QOS_ORDINARY169_PASS_REBUILT_OLD_SOURCE_PUBLIC_RED_CONFIRMED'
 assert all(e[k] for k in ['reuse_pins_stable','baseline_and_freeze_stable','sources_stable','dependencies_stable','inherited_stable','objects_stable','archives_stable','binaries_stable','parent_fds_stable','parent_threads_stable','all_children_gone']);assert e['head_after']==plan['base']
if __name__=='__main__':
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--prepare',action='store_true');parser.add_argument('--execute',action='store_true');parser.add_argument('--plan',type=pathlib.Path);args=parser.parse_args();assert args.prepare != args.execute,'choose only --prepare or --execute --plan PATH'
 if args.prepare:prepare()
 else:assert args.plan is not None;execute(args.plan.resolve())

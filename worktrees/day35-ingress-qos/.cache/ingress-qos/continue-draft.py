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
def canonical_dependencies(obj,cwd):
 dp=pathlib.Path(str(obj)+'.d');raw=shlex.split(dp.read_text().replace('\\\n',' ').split(':',1)[1]);mapping=[];pins={}
 for value in raw:
  path=pathlib.Path(value);path=(path if path.is_absolute() else pathlib.Path(cwd)/path).resolve(strict=True);key=str(path);digest=sha(path);assert key not in pins or pins[key]==digest;pins[key]=digest;mapping.append({'raw':value,'resolved':key,'sha256':digest})
 assert len(mapping)==len(raw) and {v['resolved'] for v in mapping}==set(pins)
 return {'raw_depfile':str(dp),'raw_depfile_sha256':sha(dp),'compile_cwd':str(cwd),'raw_entry_count':len(raw),'canonical_entry_count':len(pins),'raw_to_resolved':mapping},pins

def header_guard(unit,pins):
 names=set(pins);header=str((ROOT/'services/lobby/include/lobby/LobbyAuthority.h').resolve());private=str((ROOT/'services/lobby/src/RoomIngress.h').resolve());qos=str((ROOT/'services/lobby/src/IngressQos.h').resolve());co=str((ROOT/'services/lobby/include/lobby/RoomCoordinator.h').resolve());assert header in names and all(path==header for path in names if path.endswith('/lobby/LobbyAuthority.h'))
 assert all(path==private for path in names if path.endswith('/RoomIngress.h'))
 if unit['source'] in ['services/lobby/src/LobbyAuthority.cpp','services/lobby/src/RoomIngress.cpp','services/lobby/src/LobbyService.cpp'] or unit.get('baseline_current_Stats_ABI'):assert private in names
 if unit['source'] in ['services/lobby/src/LobbyAuthority.cpp','tests/lobby/LobbyAuthorityTest.cpp']:assert qos in names
 if unit['source'] in ['services/lobby/src/LobbyService.cpp','services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp']:assert co in names
 if unit.get('baseline_current_Stats_ABI'):assert qos not in names
 return {'AH_public_current':header,'private_Ingress_current':private if private in names else None,'private_QoS_current':qos if qos in names else None,'Co_public_current':co if co in names else None,'baseline_current_Stats_ABI':bool(unit.get('baseline_current_Stats_ABI'))}

def prepare():
 assert read(['git','rev-parse','HEAD'])==HEAD
 previous=CACHE/'normal-20261107-045219-110814-92863/evidence.json';prior=json.loads(previous.read_text());old=json.loads(pathlib.Path(prior['plan']).read_text());oldout=pathlib.Path(prior['outdir']);audit=oldout/'post-audit.json'
 assert sha(previous)=='da957cf38bbf86e27067d2733fd2741a3a0ed576462da93d113c0dc0a9adb1e3' and sha(audit)=='cad1e7f637e50d82a490d1eee3d86f2f61a65253b8653ec6004ff0e9f34a4bdc';assert prior['state']=='FAILED_PRESERVED' and prior['all_children_gone'] and len(prior['commands'])==6 and all(v['rc']==0 for v in prior['commands']) and not prior.get('test_results')
 current=sources();assert current==prior['sources_before']==old['sources'];assert sha(CACHE/'source-freeze.json')==old['freeze_sha256'];plan=json.loads(json.dumps(old));plan.update(state='SOURCE_ONLY_CANONICAL_DEP_CONTINUATION_NOT_RUN',runner=str(pathlib.Path(__file__).resolve()),runner_sha256=sha(__file__),sources=current)
 objects=prior['objects'];assert len(objects)==6;units={pathlib.Path(v['object']).name:v for v in old['compiles']};records={};deps={};ds={};headers={};members_by_name={}
 for obj,digest in objects.items():
  assert sha(obj)==digest;unit=units[pathlib.Path(obj).name];record,pins=canonical_dependencies(obj,unit['cwd']);assert all(prior['dependency_hashes'][row['raw']]==row['sha256'] for row in record['raw_to_resolved']);records[obj]=record;deps.update(pins);ds[record['raw_depfile']]=record['raw_depfile_sha256'];headers[obj]=header_guard(unit,pins);members_by_name[pathlib.Path(obj).name]=obj
 mapfile=CACHE/('reuse-dependency-map-'+stamp()+'.json');mapfile.write_text(json.dumps(records,indent=2)+'\n');plan['compiles']=[unit for unit in old['compiles'] if pathlib.Path(unit['object']).name not in members_by_name];assert len(plan['compiles'])==3
 for link in plan['links']:link['argv']=[members_by_name.get(pathlib.Path(arg).name,arg) if arg.startswith('{OUT}/') and arg.endswith('.o') else arg for arg in link['argv']]
 pins={**old['baseline_pins']}
 for path in [previous,audit,CACHE/'normal.py',pathlib.Path(prior['plan']),CACHE/'source-freeze.json',mapfile]:pins[str(path)]=sha(path)
 for obj in objects:
  log=oldout/('compile-'+pathlib.Path(units[pathlib.Path(obj).name]['source']).stem+'.log');assert log.is_file();pins[str(log)]=sha(log)
 plan.update(reused_objects=objects,reused_dependency_pins=deps,reused_current_view_pins={},reused_d_files=ds,reused_header_users=headers,reused_member_objects=members_by_name,retained_artifact_pins=pins,reuse_dependency_map_file=str(mapfile),reuse_dependency_map_sha256=sha(mapfile))
 for path,value in plan['inherited'].items():assert sha(path)==value['sha256'] and (not path.endswith('.a') or members(path)==value['members'])
 plan['scope']='Reuse6 successfully compiled immutable objects after full canonical .d/source/header/pin proof; compile remaining3TU only. Create5AR/4links; no tests ran previously, allcandidate169+publicbaseline1=170 actual new executions. Keep all original raw/dotd bytes and raw->resolved dependency mapping.'
 plan['continuation']={'prior_evidence':str(previous),'prior_evidence_sha256':sha(previous),'prior_failure':'Raw .d spelling contained tests/lobby/../../ for correct QoS header; exact lexical guard failed. No product or compiler failure; actual test executions0.','allowed_runner_change':'Canonicalize every dependency relative to actual compilecwd before all headerguards/hashes; preserve raw .d SHA and complete raw-to-resolved mapping.','source_test_changes':False}
 plan['closure'].update(candidate_fresh_TUs=2,baseline_fresh_old_source_current_ABI_TUs=1,fresh_TUs=3,reused_successful_TUs=6,reused_successful_candidate_TUs=6,candidate_TU_union=8,AH_header_user_TU_union_including_baseline=9,actual_planned_executions=170)
 path=CACHE/('continuation-plan-'+stamp()+'.json');path.write_text(json.dumps(plan,indent=2)+'\n');print(json.dumps({'plan':str(path),'sha256':sha(path),'runner_sha256':sha(__file__),'closure':plan['closure'],'reuse_mapping':str(mapfile),'reuse_mapping_sha256':sha(mapfile)}));return path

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
 for key in ['baseline_pins','reused_objects','reused_dependency_pins','reused_current_view_pins','reused_d_files','retained_artifact_pins']:
  for p,h in plan[key].items():assert sha(p)==h,(key,p)
 assert sha(CACHE/'source-freeze.json')==plan['freeze_sha256']
 for p,v in plan['inherited'].items():assert sha(p)==v['sha256'],p
 out=CACHE/('continuation-'+stamp());out.mkdir();e={'state':'STARTING','plan':str(path),'plan_sha256':sha(path),'runner_sha256':sha(__file__),'outdir':str(out),'commands':[],'sources_before':sources(),'parent_before':resources()};end=time.monotonic()+plan['timeouts']['global_seconds']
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
  e['reused_objects']=plan['reused_objects'];e['reused_header_users']=plan['reused_header_users'];e['header_users_from_actual_d']={};e['raw_dependency_mapping_files']={};e['raw_dependency_file_pins']={};e['dependency_hashes']={};e['objects']={}
  for unit in plan['compiles']:
   run('compile-'+pathlib.Path(unit['source']).stem,unit['argv'],unit['cwd'],plan['timeouts']['compile_seconds']);obj=pathlib.Path(render(unit['object']));e['objects'][str(obj)]=sha(obj);record,pins=canonical_dependencies(obj,unit['cwd']);e['raw_dependency_file_pins'][record['raw_depfile']]=record['raw_depfile_sha256'];mapping=out/('dependency-map-'+obj.name+'.json');mapping.write_text(json.dumps(record,indent=2)+'\n');e['raw_dependency_mapping_files'][str(mapping)]=sha(mapping);e['dependency_hashes'].update(pins);e['header_users_from_actual_d'][unit['source']]=header_guard(unit,pins)
  e['archives']={}
  for a in plan['archives']:
   target=render(a['path']);objects=[plan['reused_member_objects'].get(name,str(out/name)) for name in a['members']];run('archive-'+pathlib.Path(target).stem,['ar','qc',target,*objects],out,15);run('index-'+pathlib.Path(target).stem,['ranlib',target],out,15);actual=members(target);assert [x['member'] for x in actual]==a['members'];e['archives'][target]={'sha256':sha(target),'members':actual}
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
  union=[n for k,v in e['test_results'].items() if k!='AHSourceBaseline' for n in v['names']];assert len(union)==len(set(union))==plan['union_unique'];e['union_unique']=len(union);assert e['old_source_qos_red_confirmed'];e['state']='QOS_CONTINUATION169_PASS_REBUILT_OLD_SOURCE_PUBLIC_RED_CONFIRMED'
 except BaseException:e['state']='FAILED_PRESERVED';e['traceback']=traceback.format_exc()
 finally:
  e['reuse_pins_stable']=all(sha(p)==h for key in ['reused_objects','reused_dependency_pins','reused_current_view_pins','reused_d_files','retained_artifact_pins'] for p,h in plan[key].items());e['baseline_and_freeze_stable']=all(sha(p)==h for p,h in plan['baseline_pins'].items()) and sha(CACHE/'source-freeze.json')==plan['freeze_sha256'];e['sources_after']=sources();e['sources_stable']=e['sources_before']==e['sources_after'];e['head_after']=read(['git','rev-parse','HEAD']);e['dependencies_stable']=all(sha(p)==h for p,h in e.get('dependency_hashes',{}).items()) and all(sha(p)==h for p,h in e.get('raw_dependency_mapping_files',{}).items()) and all(sha(p)==h for p,h in e.get('raw_dependency_file_pins',{}).items());e['inherited_stable']=all(sha(p)==v['sha256'] for p,v in plan['inherited'].items());e['objects_stable']=all(sha(p)==h for p,h in e.get('objects',{}).items());e['archives_stable']=all(sha(p)==v['sha256'] for p,v in e.get('archives',{}).items());e['binaries_stable']=all(sha(p)==h for p,h in e.get('binaries',{}).items());e['parent_after']=resources();e['parent_fds_stable']=e['parent_before']['fds']==e['parent_after']['fds'];e['parent_threads_stable']=e['parent_before']['threads']==e['parent_after']['threads'];e['all_children_gone']=all(x.get('pid_gone') and not x.get('remaining_group') for x in e['commands']);save();print(json.dumps({'state':e['state'],'evidence':str(out/'evidence.json'),'all_children_gone':e['all_children_gone']}),flush=True)
 assert e['state']=='QOS_CONTINUATION169_PASS_REBUILT_OLD_SOURCE_PUBLIC_RED_CONFIRMED'
 assert all(e[k] for k in ['reuse_pins_stable','baseline_and_freeze_stable','sources_stable','dependencies_stable','inherited_stable','objects_stable','archives_stable','binaries_stable','parent_fds_stable','parent_threads_stable','all_children_gone']);assert e['head_after']==plan['base']
if __name__=='__main__':
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--prepare',action='store_true');parser.add_argument('--execute',action='store_true');parser.add_argument('--plan',type=pathlib.Path);args=parser.parse_args();assert args.prepare != args.execute,'choose only --prepare or --execute --plan PATH'
 if args.prepare:prepare()
 else:assert args.plan is not None;execute(args.plan.resolve())

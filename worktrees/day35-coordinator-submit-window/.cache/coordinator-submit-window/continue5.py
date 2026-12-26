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
 freeze_path=CACHE/'warm-measurement-freeze.json';freeze=json.loads(freeze_path.read_text());previous=CACHE/'normal-20261107-020710-068913-77187/evidence.json';prior=json.loads(previous.read_text());old=json.loads(pathlib.Path(prior['plan']).read_text());oldout=pathlib.Path(prior['outdir'])
 assert sha(previous)=='b215433ea6758c6cd88b8950e97381ad01bd561df55908c76dcc0dd5b5d3e01d' and prior['state']=='FAILED_PRESERVED' and prior['all_children_gone']
 audit=oldout/'post-audit.json';assert sha(audit)=='587b7572e1fe14567ea13ff0335ebdd9af75c1f14fd49af81ca8548f1ebd7fd8';audit_value=json.loads(audit.read_text())
 current=sources();changed=[n for n,h in current.items() if prior['sources_before'].get(n)!=h];assert changed==['tests/lobby/RoomCoordinatorTest.cpp'],changed
 for rel,h in freeze['production_sha256'].items():assert current[rel]==h==old['freeze']['production_sha256'][rel]
 test='tests/lobby/RoomCoordinatorTest.cpp';assert current[test]==freeze['test_sha256'];saved=CACHE/'qa-before-b64-qualification.cpp';assert sha(saved)==prior['sources_before'][test]=='267ef88bc235cedaf1a4b7e0bb77376f882d4ce804dba520bdffce795effa558'
 marker='TwoFullB64SubmissionsShareOneAuthorityTransaction';assert saved.read_text().split(marker)[0]==(ROOT/test).read_text().split(marker)[0],'previous41 cases or old-red helper changed'
 plan=json.loads(json.dumps(old));plan.update(state='SOURCE_ONLY_CONTINUATION_PLAN_NOT_RUN',runner=str(pathlib.Path(__file__).resolve()),runner_sha256=sha(__file__),sources=current,freeze=freeze,freeze_sha256=sha(freeze_path))
 for label,_,name in SUITES:
  names=[m.group(1)+'.'+m.group(2) for m in re.finditer(r'TEST(?:_F)?\(\s*(\w+)\s*,\s*(\w+)\s*\)',(ROOT/'tests/lobby'/name).read_text())];assert names==old['inventories'][label]
 assert [len(old['inventories'][k]) for k,_,_ in SUITES]==[87,32,42]
 objects={**old['reused_objects'],**{p:h for p,h in prior['objects'].items() if not p.endswith('/RoomCoordinatorTest.cpp.o')}};assert len(objects)==8
 deps={**old['reused_dependency_pins'],**{p:h for p,h in prior['dependency_hashes'].items() if p!=str(ROOT/test)}};d_files=dict(old['reused_d_files']);header_users=dict(old['reused_header_users'])
 for obj,h in objects.items():
  assert sha(obj)==h;dp=pathlib.Path(obj+'.d');d_files[str(dp)]=sha(dp);names=shlex.split(dp.read_text().replace('\\\n',' ').split(':',1)[1])
  for dep in names:assert sha(dep)==deps[dep],(obj,'dependency changed',dep)
  header_users[obj]=[n for n in names if n.endswith(('/lobby/RoomCoordinator.h','/lobby/LobbyAuthority.h','/RoomIngress.h'))]
 for p,h in deps.items():assert sha(p)==h,p
 inherited=json.loads(json.dumps(old['inherited']));replacements={}
 for p,v in prior['archives'].items():assert sha(p)==v['sha256'] and members(p)==v['members'];inherited[p]=v;replacements['{OUT}/'+pathlib.Path(p).name]=p
 for p,v in inherited.items():assert sha(p)==v['sha256'] and (not p.endswith('.a') or members(p)==v['members'])
 plan['compiles']=[v for v in old['compiles'] if v['source']==test];assert len(plan['compiles'])==1;plan['archives']=[];plan['inherited']=inherited;plan['links']=[v for v in old['links'] if v['label']=='Co'];assert len(plan['links'])==1
 for link in plan['links']:link['argv']=[replacements.get(a,a) for a in link['argv']]
 pins={**old['baseline_pins']};retained={}
 for label in ['AH','Service']:
  xml=oldout/(label+'.xml');root=ET.parse(xml).getroot();cases=root.findall('.//testcase');value=prior['test_results'][label];assert sha(xml)==audit_value['suite_counts'][label]['sha256'];assert int(root.attrib['tests'])==len(old['inventories'][label])
  assert all(value[k]==0 for k in ['failures','errors','disabled','skipped']) and all(int(root.attrib.get(k,0))==0 for k in ['failures','errors','disabled']) and all(x.find('failure') is None and x.find('error') is None and x.find('skipped') is None for x in cases)
  assert sorted(x.attrib['classname']+'.'+x.attrib['name'] for x in cases)==sorted(old['inventories'][label]);retained[label]=value
 assert prior['old_ee1_expected_red_confirmed'] and prior['old_window_property']==['0'];bx=ET.parse(oldout/'CoBaseline.xml').getroot();assert int(bx.attrib['tests'])==int(bx.attrib['failures'])==1;assert sha(oldout/'CoBaseline.xml')==audit_value['suite_counts']['CoBaseline']['sha256']
 for name in ['evidence.json','post-audit.json','AH.xml','Service.xml','Co.xml','CoBaseline.xml','run-AH.log','run-Service.log','run-Co.log','run-CoBaseline.log']:
  path=oldout/name;pins[str(path)]=sha(path)
 for path in [saved,CACHE/'normal.py',pathlib.Path(prior['plan']),CACHE/'qa-source-freeze.json']:pins[str(path)]=sha(path)
 second=CACHE/'continuation-20261107-021929-257330-78866';assert sha(second/'evidence.json')=='661055acfd23e828777271615cb5bede986dbecafe00178fd9701f0795a20dba' and sha(second/'post-audit.json')=='0576e12db1082f3924a5babd953b26e3c5fb5ab26c225f87d1ecc805e8f3c2fd'
 for path in [second/'evidence.json',second/'post-audit.json',second/'Co.xml',second/'run-Co.log',CACHE/'continue.py',CACHE/'qualification-freeze.json',CACHE/'continuation-plan-20261107-021809-977362-78791.json',CACHE/'qa-before-b64-streaming.cpp']:pins[str(path)]=sha(path)
 assert sha(CACHE/'continue.py')=='1bff88e836b8147129f171aa951561d45d2e27bae1449e6369cee208630a4197' and sha(CACHE/'qa-before-b64-streaming.cpp')=='fd69302df3dfedcde6c29762714656d6232bc3fabb4325159326abe0b3743808'
 third=CACHE/'continuation2-20261107-022831-868551-79603';assert sha(third/'evidence.json')=='3cd9f293372dfb77d38b4f79c14ffba47779d8637148586d7625ed83199e86dd' and sha(third/'post-audit.json')=='691c57a475b50b9fe0c74efa9571afa47ba5d67d248e619c138b0b9558b146ec'
 for path in [third/'evidence.json',third/'post-audit.json',third/'Co.xml',third/'run-Co.log',CACHE/'continue2.py',CACHE/'streaming-freeze.json',CACHE/'continuation2-plan-20261107-022656-598142-79547.json',CACHE/'qa-before-b64-clock-qualification.cpp']:pins[str(path)]=sha(path)
 assert sha(CACHE/'continue2.py')=='f97f4c10d661c1b1065c42f0563fe1667eae3fa68c19cefca57e060ea5e081a9' and sha(CACHE/'qa-before-b64-clock-qualification.cpp')=='821b65c6cb8e3bd138b8a728fb24cc6dc277a6c91427c840ef25dd713595d5b6'
 for path in [CACHE/'continue3.py',CACHE/'clock-qualification-freeze.json',CACHE/'continuation3-plan-20261107-023837-212019-80399.json']:pins[str(path)]=sha(path)
 assert sha(CACHE/'continue3.py')=='5ad5b74c65db9737196ab1262942021f53fbb43ce5f2a1d1a9119f46fd0f776c' and sha(CACHE/'continuation3-plan-20261107-023837-212019-80399.json')=='2444fd0e765f6db4d6b088fc7de2a7315294e674a8220d3af17e2a2c6057774d'
 fourth=CACHE/'continuation4-20261107-024721-809447-81092';assert sha(fourth/'evidence.json')=='c6ae3cbe61a712bb0cfa9e91837602b3ee0ca9636813bfebddcaf86aed839e19' and sha(fourth/'post-audit.json')=='697c4b66c54d509f1d4f777b639f392758dfc97f79670f1fd770e7faaecf5ef4'
 for path in [fourth/'evidence.json',fourth/'post-audit.json',fourth/'Co.xml',fourth/'run-Co.log',CACHE/'continue4.py',CACHE/'applied-clock-freeze.json',CACHE/'continuation4-plan-20261107-024513-041815-81027.json']:pins[str(path)]=sha(path)
 assert sha(CACHE/'continue4.py')=='19cd38d34c38e75184315dc312783633f8584f1445f0be452a830ecb3ff2b2a3'
 for label in ['AH','Service','CoBaseline']:
  path=oldout/label;assert sha(path)==prior['binaries'][str(path)];pins[str(path)]=sha(path)
 plan.update(reused_objects=objects,reused_dependency_pins=deps,reused_current_view_pins=old['reused_current_view_pins'],reused_d_files=d_files,reused_header_users=header_users,retained_artifact_pins=pins,retained_test_results=retained)
 plan['scope']='Only fresh CoTest, one relink, current Co42 ordinary execution. AH87/Service32 and old-ee1 expected-red proof retained with exact frozen artifacts; not executed again.'
 plan['continuation']={'prior_evidence':str(previous),'prior_evidence_sha256':sha(previous),'old_test_sha256':sha(saved),'new_test_sha256':current[test],'allowed_change':'Only B64 fixture: same final Co/proxies first warm128 real logical1 images and drain all loans; retain warm rejected counters as unknown origin. Then same installed owners measure pulse2, strict zero new Co rejects/Apply128/ExecuteOK128/Stage0/Activate0/image+1/128B64/revision1. All earlier41 cases and old-red helper byte-identical; RPC1000ms unchanged.','first_failure':'B64 first WAL pause not entered; original Admin result unrecorded, actual status and cause unknown.','second_failure':'Strict held reply qualification found duplicate room1 before Admin call; no packing witness or Admin status.','third_failure':'Admin numeric status6 observed. Root source audit maps CANCELLED to real Authority expiration versus injected Co deadline lag after bootstrap; no packing witness.','fourth_failure':'Real packing128/B64/revision1 witnessed, but rejected0->70 failed both original assertions; rejection origins remain unknown. All four raw failures retained.'}
 plan['closure']={'fresh_TUs':1,'fresh_links':1,'fresh_AR':0,'reused_objects':8,'reused_normal_objects':7,'retained_oldCo_object':1,'physical_AR_union_including_retained_oldred':24,'physical_members':55,'candidate_AR_union':23,'candidate_members':54,'current_executions':42,'retained_AH':87,'retained_Service':32,'current_union_unique_with_retained':161,'retained_old_red_executions':1,'no_claim_of_162_current_executions':True,'reused_actual_header_users':header_users}
 path=CACHE/('continuation5-plan-'+stamp()+'.json');path.write_text(json.dumps(plan,indent=2)+'\n');print(json.dumps({'plan':str(path),'sha256':sha(path),'runner_sha256':sha(__file__),'closure':plan['closure']}));return path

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
 assert sha(CACHE/'warm-measurement-freeze.json')==plan['freeze_sha256']
 for p,v in plan['inherited'].items():assert sha(p)==v['sha256'],p
 out=CACHE/('continuation5-'+stamp());out.mkdir();e={'state':'STARTING','plan':str(path),'plan_sha256':sha(path),'runner_sha256':sha(__file__),'outdir':str(out),'commands':[],'sources_before':sources(),'parent_before':resources()};end=time.monotonic()+plan['timeouts']['global_seconds']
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
   coordinator_header=str(ROOT/'services/lobby/include/lobby/RoomCoordinator.h');assert coordinator_header in names;e['fresh_Co_header_users_from_actual_d'][c['source']]=coordinator_header
   if c['source']=='services/lobby/src/LobbyService.cpp':
    private_header=str(ROOT/'services/lobby/src/RoomIngress.h');assert private_header in names;e['private_header_users_from_actual_d'][c['source']]=private_header
  e['archives']={}
  for a in plan['archives']:
   target=render(a['path']);objects=[str(out/name) for name in a['members']];run('archive-'+pathlib.Path(target).stem,['ar','qc',target,*objects],out,15);run('index-'+pathlib.Path(target).stem,['ranlib',target],out,15);actual=members(target);assert [x['member'] for x in actual]==a['members'];e['archives'][target]={'sha256':sha(target),'members':actual}
  e['binaries']={}
  for l in plan['links']:
   run('link-'+l['label'],l['argv'],l['cwd'],plan['timeouts']['link_seconds']);q=render(l['binary']);e['binaries'][q]=sha(q)
  e['test_results']=json.loads(json.dumps(plan['retained_test_results']));e['retained_suites_not_rerun']=['AH','Service'];e['retained_old_ee1_red_proof']=True;e['current_executions']=42
  for l in plan['links']:
   label=l['label'];binary=render(l['binary']);run('inventory-'+label,[binary,'--gtest_list_tests'],out,15);suite='';names=[]
   for line in (out/('inventory-'+label+'.log')).read_text().splitlines():
    if line and not line.startswith(' ') and line.endswith('.'):suite=line.strip()
    elif line.startswith('  ') and suite:names.append(suite+line.strip().split(' #')[0])
   assert sorted(names)==sorted(plan['inventories']['Co' if label=='CoBaseline' else label])
   if label=='CoBaseline':names=plan['freeze']['baseline_cases']
   xml=out/(label+'.xml');rc=run('run-'+label,[binary,'--gtest_output=xml:'+str(xml)]+(['--gtest_filter='+':'.join(names)] if label=='CoBaseline' else []),out,plan['timeouts']['suite_seconds'],allow_failure=True);r=ET.parse(xml).getroot();cases=r.findall('.//testcase');result={'tests':int(r.attrib['tests']),'failures':int(r.attrib['failures']),'errors':int(r.attrib.get('errors',0)),'disabled':int(r.attrib.get('disabled',0)),'skipped':sum(c.find('skipped') is not None for c in cases),'names':[c.attrib['classname']+'.'+c.attrib['name'] for c in cases]};e['test_results'][label]=result;assert result['tests']==len(names) and sorted(result['names'])==sorted(names) and result['errors']==result['disabled']==result['skipped']==0
   if label=='CoBaseline':
    text='\n'.join(node.attrib.get('message','')+' '+(node.text or '') for node in r.findall('.//failure'));assert rc==1 and result['failures']==1 and all(needle in text for needle in plan['freeze']['baseline_failure_needles']),('oldcase did not fail at expected window assertion',rc,text);properties=[p.attrib.get('value') for p in r.findall('.//property') if p.attrib.get('name')=='two_submissions_before_first_wal_ack'];assert properties==['0'],properties;e['retained_old_ee1_red_proof']=True;e['old_expected_failure_text']=text;e['old_window_property']=properties
   else:
     assert rc==0 and result['failures']==0
     if label=='Co':
      target=[c for c in cases if c.attrib['classname']+'.'+c.attrib['name'] in plan['freeze']['baseline_cases']];assert len(target)==1;properties=[p.attrib.get('value') for p in target[0].findall('.//property') if p.attrib.get('name')=='two_submissions_before_first_wal_ack'];assert properties==['1'],properties;e['candidate_window_property']=properties;packed=[c for c in cases if c.attrib['name']=='TwoFullB64SubmissionsShareOneAuthorityTransaction'];assert len(packed)==1;witness={p.attrib['name']:p.attrib.get('value') for p in packed[0].findall('.//property')};assert witness.get('packed_apply_actions')=='128' and witness.get('coordinator_batch_limit')=='64' and witness.get('authority_revision_delta_for_128_apply')=='1',witness;e['B64_packing_witness']=witness;expected={'warmup_apply_callbacks':'128','measured_rejected_delta':'0','measured_apply_callback_delta':'128','measured_image_logical_delta':'1','measured_owner_activation_delta':'0','measured_proxy_execute_OK_replies_delta':'128','measured_proxy_stage_parsed_requests_delta':'0','measured_proxy_activate_parsed_requests_delta':'0'};assert all(witness.get(k)==v for k,v in expected.items()),witness;assert int(witness['warmup_rejected_unknown_origin'])>=0 and int(witness['measured_rejected'])==int(witness['warmup_rejected_unknown_origin']);assert all(int(witness['warmup_proxy_'+node+'_'+kind])>=0 for node in ['a','b'] for kind in ['execute_OK_replies','stage_parsed_requests','activate_parsed_requests']);e['warm_measurement_witness']=witness
  union=[n for k,v in e['test_results'].items() if k!='CoBaseline' for n in v['names']];assert len(union)==len(set(union))==plan['union_unique'];e['union_unique']=len(union);assert e['retained_old_ee1_red_proof'];e['state']='CONTINUATION5_ORDINARY_PASS_RETAINED_OLD_EE1_RED'
 except BaseException:e['state']='FAILED_PRESERVED';e['traceback']=traceback.format_exc()
 finally:
  e['reuse_pins_stable']=all(sha(p)==h for key in ['reused_objects','reused_dependency_pins','reused_current_view_pins','reused_d_files','retained_artifact_pins'] for p,h in plan[key].items());e['baseline_and_freeze_stable']=all(sha(p)==h for p,h in plan['baseline_pins'].items()) and sha(CACHE/'warm-measurement-freeze.json')==plan['freeze_sha256'];e['sources_after']=sources();e['sources_stable']=e['sources_before']==e['sources_after'];e['head_after']=read(['git','rev-parse','HEAD']);e['dependencies_stable']=all(sha(p)==h for p,h in e.get('dependency_hashes',{}).items());e['inherited_stable']=all(sha(p)==v['sha256'] for p,v in plan['inherited'].items());e['objects_stable']=all(sha(p)==h for p,h in e.get('objects',{}).items());e['archives_stable']=all(sha(p)==v['sha256'] for p,v in e.get('archives',{}).items());e['binaries_stable']=all(sha(p)==h for p,h in e.get('binaries',{}).items());e['parent_after']=resources();e['parent_fds_stable']=e['parent_before']['fds']==e['parent_after']['fds'];e['parent_threads_stable']=e['parent_before']['threads']==e['parent_after']['threads'];e['all_children_gone']=all(x.get('pid_gone') and not x.get('remaining_group') for x in e['commands']);save();print(json.dumps({'state':e['state'],'evidence':str(out/'evidence.json'),'all_children_gone':e['all_children_gone']}),flush=True)
 assert e['state']=='CONTINUATION5_ORDINARY_PASS_RETAINED_OLD_EE1_RED'
 assert all(e[k] for k in ['reuse_pins_stable','baseline_and_freeze_stable','sources_stable','dependencies_stable','inherited_stable','objects_stable','archives_stable','binaries_stable','parent_fds_stable','parent_threads_stable','all_children_gone']);assert e['head_after']==plan['base']
if __name__=='__main__':
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--prepare',action='store_true');parser.add_argument('--execute',action='store_true');parser.add_argument('--plan',type=pathlib.Path);args=parser.parse_args();assert args.prepare != args.execute,'choose only --prepare or --execute --plan PATH'
 if args.prepare:prepare()
 else:assert args.plan is not None;execute(args.plan.resolve())

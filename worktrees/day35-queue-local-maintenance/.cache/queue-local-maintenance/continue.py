#!/usr/bin/env python3
"""Prepare a pinned plan; native work requires an explicit --execute --plan PATH."""
import pathlib,subprocess,json,hashlib,shlex,os,time,datetime,signal,traceback,re,argparse,xml.etree.ElementTree as ET
ROOT=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-queue-local-maintenance')
CAN=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
CACHE=ROOT/'.cache/queue-local-maintenance'
HEAD='99b2a2a53dc4593d3808b5a648e3fc64be5ac2a3'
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
 freeze_path=CACHE/'continuation-freeze.json';freeze=json.loads(freeze_path.read_text())
 previous=CACHE/'normal-20261107-000912-471780-65237/evidence.json';prior=json.loads(previous.read_text());old=json.loads(pathlib.Path(prior['plan']).read_text())
 assert prior['state']=='FAILED_PRESERVED' and prior['all_children_gone'] and 'actual canonical bytes differ' in prior['traceback']
 assert sha(previous)=='26120541759c78e0a8334fbec73ece5dc0ed40c0d4ed46fff2405306c53f13c8'
 current=sources();changed=[n for n,h in current.items() if prior['sources_before'].get(n)!=h];assert changed==['tests/lobby/LobbyAuthorityTest.cpp'],changed
 assert current['services/lobby/src/LobbyAuthority.cpp']==freeze['authority_sha256']=='911d22882d37f3c6645162985f60099ddcbb289ea5881a7b40ed95ae62cb09dc'
 assert current['tests/lobby/LobbyAuthorityTest.cpp']==freeze['test_sha256']
 assert freeze['authority_count']==84 and freeze['new_cases']==old['freeze']['new_cases']
 plan=json.loads(json.dumps(old));plan.update(state='SOURCE_ONLY_CONTINUATION_PLAN_NOT_RUN',runner=str(pathlib.Path(__file__).resolve()),runner_sha256=sha(__file__),sources=current,freeze=freeze,freeze_sha256=sha(freeze_path))
 for label,_,name in SUITES:
  names=[m.group(1)+'.'+m.group(2) for m in re.finditer(r'TEST(?:_F)?\(\s*(\w+)\s*,\s*(\w+)\s*\)',(ROOT/'tests/lobby'/name).read_text())];assert names==old['inventories'][label]
 testsrc=str(ROOT/'tests/lobby/LobbyAuthorityTest.cpp');deps={p:h for p,h in prior['dependency_hashes'].items() if p!=testsrc}
 for p,h in deps.items():assert sha(p)==h,('dependency changed',p)
 reused={p:h for p,h in prior['objects'].items() if not p.endswith('/LobbyAuthorityTest.cpp.o')};assert len(reused)==8
 header=str(ROOT/'services/lobby/include/lobby/LobbyAuthority.h');d_files={};actual_users={}
 for obj,h in reused.items():
  assert sha(obj)==h;dp=pathlib.Path(obj+'.d');names=shlex.split(dp.read_text().replace('\\\n',' ').split(':',1)[1]);assert header in names
  for dep in names:assert prior['dependency_hashes'][dep]==sha(dep),(obj,'dependency changed',dep)
  d_files[str(dp)]=sha(dp);actual_users[obj]=header
 replacements={}
 for archive in old['archives']:
  q=str(pathlib.Path(prior['outdir'])/pathlib.Path(archive['path']).name);value=prior['archives'][q];assert sha(q)==value['sha256'] and members(q)==value['members'];replacements[archive['path']]=q;plan['inherited'][q]=value
 assert len(replacements)==5
 for p,v in old['inherited'].items():assert sha(p)==v['sha256'] and (not p.endswith('.a') or members(p)==v['members'])
 plan['compiles']=[c for c in old['compiles'] if c['source']=='tests/lobby/LobbyAuthorityTest.cpp'];assert len(plan['compiles'])==1
 plan['archives']=[];plan['links']=[l for l in plan['links'] if l['label'] in ['AHBaseline','AH']];assert len(plan['links'])==2
 for link in plan['links']:link['argv']=[replacements.get(arg,arg) for arg in link['argv']]
 prior_audit_path=pathlib.Path(prior['outdir'])/'post-audit.json';assert sha(prior_audit_path)=='675e6ce42b48202d42c8875e84066c71e2921328a7f5488f47fcd869e3eb462b';prior_audit=json.loads(prior_audit_path.read_text())
 retained={};pins={}
 for label in ['Service','Co']:
  xml=pathlib.Path(prior['outdir'])/(label+'.xml');root=ET.parse(xml).getroot();cases=root.findall('.//testcase');value=prior['test_results'][label]
  assert sha(xml)==prior_audit['xml_preserved'][label+'.xml']['sha256'] and xml.stat().st_size==prior_audit['xml_preserved'][label+'.xml']['bytes']
  assert int(root.attrib['tests'])==len(value['names']) and all(value[k]==0 for k in ['failures','errors','disabled','skipped'])
  assert all(int(root.attrib.get(k,0))==0 for k in ['failures','errors','disabled']) and all(x.find('failure') is None and x.find('error') is None and x.find('skipped') is None for x in cases)
  assert sorted(x.attrib['classname']+'.'+x.attrib['name'] for x in cases)==sorted(old['inventories'][label])
  binary=str(pathlib.Path(prior['outdir'])/label);assert sha(binary)==prior['binaries'][binary];pins[str(xml)]=sha(xml);pins[binary]=sha(binary);retained[label]=value
 for name in ['evidence.json','post-audit.json','AHBaseline.xml','AH.xml','run-AHBaseline.log','run-AH.log','run-Service.log','run-Co.log','LobbyAuthorityTest.failed-source.cpp']:
  p=pathlib.Path(prior['outdir'])/name;pins[str(p)]=sha(p)
 for p in [pathlib.Path(prior['plan']),CACHE/'normal.py',CACHE/'qa-source-freeze.json']:pins[str(p)]=sha(p)
 plan['continuation']={'prior_evidence':str(previous),'prior_evidence_sha256':sha(previous),'scope':'First run: all158test executions PASS; first canonicalCore byte mismatch from default emptyRegistry epoch/session entropy investigated by Root. No production fault established; exact equality remains pending.','allowed_change':'Only new QueueLocalMaintenanceTest fixture seeds actual empty registry via real AtomicJournalCAS and recovery; no normalization or production change.','old_test_sha256':prior['sources_before']['tests/lobby/LobbyAuthorityTest.cpp'],'new_test_sha256':current['tests/lobby/LobbyAuthorityTest.cpp']}
 plan.update(reused_objects=reused,reused_dependency_hashes=deps,reused_d_files=d_files,reused_header_users=actual_users,retained_test_results=retained,retained_artifact_pins=pins)
 plan['closure']={'fresh_translation_units':1,'fresh_links':2,'fresh_archives':0,'reused_translation_units':8,'reused_cached_archives':5,'reused_cached_archive_members':7,'inherited_other_archives':19,'inherited_other_members':49,'executed_suites':{'AHBaseline':5,'AH':84},'retained_suites':{'Service':32,'Co':37},'current_candidate_union_unique':153,'additional_old_source_cases':5,'current_executions':89,'actual_header_users_from_reused_d':actual_users}
 path=CACHE/('continuation-plan-'+stamp()+'.json');path.write_text(json.dumps(plan,indent=2)+'\n');print(json.dumps({'plan':str(path),'sha256':sha(path),'runner_sha256':sha(__file__),'closure':plan['closure']}));return path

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
 assert sha(plan['baseline_source'])==plan['baseline_source_sha256'];assert sha(CACHE/'continuation-freeze.json')==plan['freeze_sha256']
 for key in ['reused_objects','reused_dependency_hashes','reused_d_files','retained_artifact_pins']:
  for p,h in plan[key].items():assert sha(p)==h,(key,p)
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
  e['header_users_from_actual_d']={};e['dependency_hashes']={};e['objects']={}
  for c in plan['compiles']:
   run('compile-'+pathlib.Path(c['source']).stem,c['argv'],c['cwd'],plan['timeouts']['compile_seconds']);obj=pathlib.Path(render(c['object']));e['objects'][str(obj)]=sha(obj);deps=pathlib.Path(str(obj)+'.d').read_text().replace('\\\n',' ');names=shlex.split(deps.split(':',1)[1]);header=str(ROOT/'services/lobby/include/lobby/LobbyAuthority.h');assert header in names,(c['source'],'new header not used');e['header_users_from_actual_d'][c['source']]=header;e['dependency_hashes'].update({p:sha(p) for p in names})
  e['archives']={}
  for a in plan['archives']:
   target=render(a['path']);objects=[str(out/name) for name in a['members']];run('archive-'+pathlib.Path(target).stem,['ar','qc',target,*objects],out,15);run('index-'+pathlib.Path(target).stem,['ranlib',target],out,15);actual=members(target);assert [x['member'] for x in actual]==a['members'];e['archives'][target]={'sha256':sha(target),'members':actual}
  e['binaries']={}
  for l in plan['links']:
   run('link-'+l['label'],l['argv'],l['cwd'],plan['timeouts']['link_seconds']);q=render(l['binary']);e['binaries'][q]=sha(q)
  e['test_results']=json.loads(json.dumps(plan['retained_test_results']));e['retained_suites_not_rerun']=['Service','Co'];e['reused_objects']=plan['reused_objects']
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
      if prop.attrib['name'] in ['canonical_core_hex','canonical_meta_hex','canonical_journal_values_hex','due_cutoff_payload_hex']:
       key=prop.attrib['name'];assert key not in values;value=prop.attrib['value'];assert re.fullmatch('[0-9a-fA-F]*',value) and len(value)%2==0;values[key]=bytes.fromhex(value)
     assert {'canonical_core_hex','canonical_meta_hex','canonical_journal_values_hex'}<=set(values)
     if name.endswith('RecoveredLegacyCountersAndUnorderedRegistryNormalizeAtWal'):assert 'due_cutoff_payload_hex' in values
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
  e['reuse_and_retained_pins_stable']=all(sha(p)==h for key in ['reused_objects','reused_dependency_hashes','reused_d_files','retained_artifact_pins'] for p,h in plan[key].items());e['baseline_and_freeze_stable']=sha(plan['baseline_source'])==plan['baseline_source_sha256'] and sha(CACHE/'continuation-freeze.json')==plan['freeze_sha256'];e['sources_after']=sources();e['sources_stable']=e['sources_before']==e['sources_after'];e['head_after']=read(['git','rev-parse','HEAD']);e['dependencies_stable']=all(sha(p)==h for p,h in e.get('dependency_hashes',{}).items());e['inherited_stable']=all(sha(p)==v['sha256'] for p,v in plan['inherited'].items());e['objects_stable']=all(sha(p)==h for p,h in e.get('objects',{}).items());e['archives_stable']=all(sha(p)==v['sha256'] for p,v in e.get('archives',{}).items());e['binaries_stable']=all(sha(p)==h for p,h in e.get('binaries',{}).items());e['parent_after']=resources();e['parent_fds_stable']=e['parent_before']['fds']==e['parent_after']['fds'];e['parent_threads_stable']=e['parent_before']['threads']==e['parent_after']['threads'];e['all_children_gone']=all(x.get('pid_gone') and not x.get('remaining_group') for x in e['commands']);save();print(json.dumps({'state':e['state'],'evidence':str(out/'evidence.json'),'all_children_gone':e['all_children_gone']}),flush=True)
 assert e['state']=='ORDINARY_AND_OLD_SOURCE_DIFFERENTIAL_PASS'
 assert all(e[k] for k in ['reuse_and_retained_pins_stable','baseline_and_freeze_stable','sources_stable','dependencies_stable','inherited_stable','objects_stable','archives_stable','binaries_stable','parent_fds_stable','parent_threads_stable','all_children_gone']);assert e['head_after']==plan['base']
if __name__=='__main__':
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--prepare',action='store_true');parser.add_argument('--execute',action='store_true');parser.add_argument('--plan',type=pathlib.Path);args=parser.parse_args();assert args.prepare != args.execute,'choose only --prepare or --execute --plan PATH'
 if args.prepare:prepare()
 else:assert args.plan is not None;execute(args.plan.resolve())

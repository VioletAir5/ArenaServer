#!/usr/bin/env python3
import pathlib,subprocess,json,hashlib,shlex,os,time,datetime,signal,traceback,xml.etree.ElementTree as ET,re
CAN=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
ISO=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-action-lanes')
REF=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-registry-restore-index-reuse/.cache/registry-restore-validation/continuation-20261106-182959/evidence.json')
OUT=ISO/'.cache/action-lanes'/('normal-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()))
OUT.mkdir()
E={'state':'STARTING','outdir':str(OUT),'commands':[],'reference':str(REF)}
def sha(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def save(): (OUT/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def proc(pid):
 try:
  s=pathlib.Path('/proc',str(pid),'stat').read_text();t=s[s.rfind(')')+2:].split();return {'pid':pid,'state':t[0],'ppid':int(t[1]),'pgid':int(t[2]),'starttoken':t[19]}
 except FileNotFoundError:return None
def resources():return {'pid':os.getpid(),'identity':proc(os.getpid()),'fds':len(list(pathlib.Path('/proc/self/fd').iterdir())),'threads':len(list(pathlib.Path('/proc/self/task').iterdir()))}
def group(pgid):
 out=[]
 for p in pathlib.Path('/proc').iterdir():
  if p.name.isdigit():
   x=proc(int(p.name))
   if x and x['pgid']==pgid:out.append(x)
 return out
def run(label,argv,cwd,timeout=240,expected=0):
 E['state']=label;save();start=time.monotonic()
 with (OUT/(label+'.log')).open('w') as log:
  p=subprocess.Popen(list(map(str,argv)),cwd=cwd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  entry={'label':label,'argv':list(map(str,argv)),'cwd':str(cwd),'identity':proc(p.pid),'stdout':str(OUT/(label+'.log'))}
  E['commands'].append(entry);save();print(json.dumps({'phase':label,'pid':p.pid,'outdir':str(OUT)}),flush=True)
  try:rc=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=5)
   entry['timed_out']=True;raise
 entry.update(rc=rc,seconds=time.monotonic()-start,pid_gone=proc(p.pid) is None,remaining_group=group(p.pid));save()
 assert not entry['remaining_group'],entry
 if expected is not None:assert rc==expected,(label,rc)
 return rc

def source_snapshot(root):
 names=subprocess.check_output(['git','ls-files','-z'],cwd=root).decode().split('\0')
 return {n:sha(root/n) for n in names if n and (root/n).is_file()}
def xml(name):
 r=ET.parse(OUT/(name+'.xml')).getroot();cases=r.findall('.//testcase')
 return {'tests':int(r.attrib['tests']),'failures':int(r.attrib['failures']),'disabled':int(r.attrib.get('disabled',0)),'errors':int(r.attrib.get('errors',0)),'skipped':sum(c.find('skipped') is not None for c in cases),'names':[c.attrib['classname']+'.'+c.attrib['name'] for c in cases]}
try:
 E['runner_sha256']=sha(__file__);E['parent_before']=resources();E['head']=subprocess.check_output(['git','rev-parse','HEAD'],cwd=CAN,text=True).strip();assert E['head']=='ceb46de5125722778d52c2e036627af251184cc3'
 E['canonical_sources_before']=source_snapshot(CAN);E['sources_before']=source_snapshot(ISO);E['reference_sha256']=sha(REF)
 ref=json.loads(REF.read_text());link=next(x for x in ref['commands'] if x['label']=='link-Co33');cwd=pathlib.Path(link['cwd']);args=link['argv']
 oldco=next(x for x in args if x.endswith('libarena_lobby_room_coordinator.green.a'))
 libraries={str((cwd/x).resolve()):sha((cwd/x).resolve()) for x in args if x.endswith('.a') or '.so' in x}
 allowed=dict(ref['inherited_after']);allowed[ref['archive']]=ref['archive_sha']
 for p,h in libraries.items():assert allowed.get(p)==h,('inherited pin mismatch',p,h,allowed.get(p))
 E['libraries_before']=libraries;E['archive_members']={}
 for p in libraries:
  if p.endswith('.a'):
   members=subprocess.check_output(['ar','t',p],text=True).splitlines();assert len(members)==len(set(members))
   E['archive_members'][p]=[{ 'member':n,'sha256':hashlib.sha256(subprocess.check_output(['ar','p',p,n])).hexdigest()} for n in members]
 # All reused libraries are from the parent-reviewed 164-case Debug/UBSan closure.
 # Record current tracked sources separately; no Release object enters this link.
 E['dependency_provenance']='Parent-reviewed 164-case Debug/UBSan closure; reused linked dependencies pinned; old Co reference replaced in both links with fresh same-ABI Co objects; fresh Test. No Release objects or added sanitizer flags.'
 commands=json.loads((CAN/'build/compile_commands.json').read_text())
 objects={}
 for rel in ['tests/lobby/RoomCoordinatorTest.cpp','services/lobby/src/RoomCoordinator.cpp']:
  original=next(x for x in commands if x['file']==str(CAN/rel));a=shlex.split(original['command']);obj=OUT/(pathlib.Path(rel).name+'.o');a[a.index('-o')+1]=str(obj);a[a.index('-c')+1]=str(ISO/rel);a+=['-MD','-MF',str(obj)+'.d'];a[1:1]=['-I'+str(ISO/'services/lobby/include'),'-I'+str(ISO/'services/lobby/src')]
  run('compile-'+pathlib.Path(rel).stem,a,original['directory']);objects[rel]=obj
 # Same-ABI mutation restores only the old aggregate enqueue capacity.
 candidate_source=(ISO/'services/lobby/src/RoomCoordinator.cpp').read_text()
 old_condition='if (actions.size() >= limit)'
 new_condition='if (dataActions.size() + controlActions.size() >= 2 * config.maxInflight)'
 assert candidate_source.count(old_condition)==1
 mutant_source=OUT/'RoomCoordinator.shared-capacity.cpp';mutant_source.write_text(candidate_source.replace(old_condition,new_condition,1))
 E['mutant']={'label':'SHARED_BUDGET_MUTANT_NOT_STOCK_BASELINE','source':str(mutant_source),'sha256':sha(mutant_source),'only_replacement':{'from':old_condition,'to':new_condition}}
 mutant_obj=OUT/'mutant/RoomCoordinator.cpp.o';mutant_obj.parent.mkdir()
 a[a.index('-o')+1]=str(mutant_obj);a[a.index('-c')+1]=str(mutant_source);a[a.index('-MF')+1]=str(mutant_obj)+'.d'
 run('compile-mutant-Co',a,original['directory']);objects['mutant']=mutant_obj
 E['fresh_objects']={str(p):sha(p) for p in objects.values()}
 E['stats_ABI']={'header':str(ISO/'services/lobby/include/lobby/RoomCoordinator.h'),'sha256':sha(ISO/'services/lobby/include/lobby/RoomCoordinator.h'),'fresh_actual_callers':['RoomCoordinator.cpp candidate','RoomCoordinator.cpp shared-capacity mutant','RoomCoordinatorTest.cpp'],'other_actual_production_caller':'LobbyService.cpp is not a member of any linked CoTest archive; no old Co or old Test object is linked','new_header_first_include':True}
 assert not any(x['member']=='LobbyService.cpp.o' for v in E['archive_members'].values() for x in v)

 # Pin every dependency actually reported by both fresh compilations.
 E['fresh_compile_dependencies']={}
 for obj in objects.values():
  dep=pathlib.Path(str(obj)+'.d').read_text().replace('\\\n',' ');paths=shlex.split(dep.split(':',1)[1]);E['fresh_compile_dependencies'][str(obj)]={p:sha(p) for p in paths}
 E['fresh_dependencies_before']={p:sha(p) for deps in E['fresh_compile_dependencies'].values() for p in deps}
 test=objects['tests/lobby/RoomCoordinatorTest.cpp'];co=objects['services/lobby/src/RoomCoordinator.cpp']
 private=OUT/'libarena_lobby_room_coordinator.a'
 run('archive-candidate',['ar','qc',private,co],OUT);run('index-candidate',['ranlib',private],OUT)
 E['candidate_archive']={'path':str(private),'sha256':sha(private),'members':subprocess.check_output(['ar','t',private],text=True).splitlines()}
 mutant_archive=OUT/'libarena_lobby_room_coordinator.shared-capacity.a'
 run('archive-mutant',['ar','qc',mutant_archive,mutant_obj],OUT);run('index-mutant',['ranlib',mutant_archive],OUT)
 E['mutant']['archive']=str(mutant_archive);E['mutant']['archive_sha256']=sha(mutant_archive)
 # Old Co archive is reference-only; both actual links replace it with fresh Co.
 E['inherited_linked_archives']={p:v for p,v in E['archive_members'].items() if p!=oldco}
 E['old_co_reference_not_linked']=oldco
 for name,archive in [('baseline',str(mutant_archive)),('candidate',str(private))]:
  a=[str(test) if x==args[4] else (archive if x==oldco else x) for x in args]
  a[a.index('-o')+1]=str(OUT/name);a=[x for x in a if not x.startswith('-Wl,-Map=')];a+=['-Wl,--wrap=fdatasync','-Wl,-Map='+str(OUT/(name+'.map'))]
  run('link-'+name,a,cwd)
 # Exactly one red regression, then one inventory query and one 35-case candidate run.
 rc=run('mutant-new1',[OUT/'baseline','--gtest_filter=RoomCoordinator.IndependentActionLanesRetainBothDataLoansBehindAdminWal','--gtest_output=xml:'+str(OUT/'mutant-new1.xml')],OUT,120,None)
 E['baseline']=xml('mutant-new1');assert rc==1 and E['baseline']['tests']==1 and E['baseline']['failures']==1 and E['baseline']['errors']==0 and E['baseline']['skipped']==0
 assert 'A completed real Data loan must retain its own lane credit' in (OUT/'mutant-new1.log').read_text()
 run('candidate-inventory',[OUT/'candidate','--gtest_list_tests'],OUT)
 suite='';inventory=[]
 for line in (OUT/'candidate-inventory.log').read_text().splitlines():
  if line and not line.startswith(' ') and line.endswith('.'):suite=line.strip()
  elif line.startswith('  ') and suite:inventory.append(suite+line.strip().split(' #')[0])
 E['inventory']=inventory;assert len(inventory)==len(set(inventory))==37
 run('candidate37',[OUT/'candidate','--gtest_output=xml:'+str(OUT/'candidate37.xml')],OUT,180)
 E['candidate']=xml('candidate37');assert E['candidate']['tests']==37 and E['candidate']['failures']==E['candidate']['errors']==E['candidate']['skipped']==E['candidate']['disabled']==0
 assert sorted(E['candidate']['names'])==sorted(inventory)
 E['state']='SHARED_CAPACITY_MUTANT_NEW1_FAILS_AND_CANDIDATE_37_PASS'
except BaseException:
 E['state']='FAILED_PRESERVED';E['traceback']=traceback.format_exc()
finally:
 E['sources_after']=source_snapshot(ISO);E['canonical_sources_after']=source_snapshot(CAN);E['sources_stable']=E.get('sources_before')==E['sources_after'];E['canonical_sources_stable']=E.get('canonical_sources_before')==E['canonical_sources_after']
 E['head_after']=subprocess.check_output(['git','rev-parse','HEAD'],cwd=CAN,text=True).strip()
 E['libraries_after']={p:sha(p) for p in E.get('libraries_before',{})};E['libraries_stable']=E.get('libraries_before')==E['libraries_after']
 E['fresh_dependencies_after']={p:sha(p) for p in E.get('fresh_dependencies_before',{})};E['fresh_dependencies_stable']=E.get('fresh_dependencies_before')==E['fresh_dependencies_after']
 E['parent_after']=resources();E['parent_fds_stable']=E['parent_before']['fds']==E['parent_after']['fds'];E['parent_threads_stable']=E['parent_before']['threads']==E['parent_after']['threads'];E['all_children_gone']=all(x.get('pid_gone') and not x.get('remaining_group') for x in E['commands'])
 save();print(json.dumps({'state':E['state'],'evidence':str(OUT/'evidence.json'),'resources':E['parent_after'],'all_children_gone':E['all_children_gone']}),flush=True)
if E['state']!='SHARED_CAPACITY_MUTANT_NEW1_FAILS_AND_CANDIDATE_37_PASS':raise SystemExit(1)
assert E['sources_stable'] and E['canonical_sources_stable'] and E['libraries_stable'] and E['fresh_dependencies_stable'] and E['parent_fds_stable'] and E['parent_threads_stable'] and E['all_children_gone']

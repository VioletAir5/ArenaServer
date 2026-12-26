#!/usr/bin/env python3
"""Frozen private registry validation; requires a separate explicit Root --run grant."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,shlex,shutil,subprocess,time,traceback,xml.etree.ElementTree as ET
ap=argparse.ArgumentParser();ap.add_argument('--run',action='store_true',required=True);ap.parse_args()
C=Path(__file__).resolve().parent;P=json.loads((C/'continuation-plan.json').read_text());R=Path(P['primary']);W=Path(P['worktree']);sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert sha(__file__)==P['runner_sha'];assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=W,text=True).strip()==P['base_commit']
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=R,text=True).strip()==P['primary_commit']
assert not subprocess.check_output(['git','status','--porcelain'],cwd=R,text=True).strip()
assert subprocess.check_output(['git','diff','--name-only'],cwd=W,text=True).splitlines()==sorted(P['source_sha'])
assert not subprocess.check_output(['git','diff','--cached','--name-only'],cwd=W,text=True).strip()
assert not any(os.environ.get(k)for k in ['LD_PRELOAD','LD_AUDIT'])
for n,h in P['source_sha'].items():assert sha(W/n)==h,n
for n,h in P['dependencies'].items():assert sha(n)==h,n
for n,h in (P['recovery_compile_dependencies']|P['unmodified_extra_source_sha']).items():assert sha(n)==h,n
for n,h in P['primary_source_sha'].items():assert sha(R/n)==h,n
future={'OnlineRegistryRecoveryTest.cpp.o','VerifiedSessionTest.cpp.o','OnlineRegistryTest.cpp.o','OnlineRegistryMaintenanceTest.cpp.o','OnlineRegistryMaintenance.cpp.o'}
for kind,rec in P['links'].items():
 for value in rec['argv']:
  if not(value.endswith('.o')or value.endswith('.a')or'.so'in value):continue
  if value.startswith('OUTPUT/'):
   assert Path(value).name in future,(kind,value);continue
  if kind=='verified'and Path(value).name in {'VerifiedSessionTest.cpp.o','OnlineRegistryRecoveryTest.cpp.o'}:continue
  q=Path(value);q=q if q.is_absolute()else Path(rec['cwd'])/q
  q=q.resolve();assert q.is_file(),(kind,str(q));assert str(q)in P['dependencies']and sha(q)==P['dependencies'][str(q)],(kind,str(q))

assert (W/'tests/lobby/OnlineRegistryRecoveryTest.cpp').read_bytes().startswith(subprocess.check_output(['git','show',P['base_commit']+':tests/lobby/OnlineRegistryRecoveryTest.cpp'],cwd=W))
O=C/('continuation-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));O.mkdir()
resource=lambda:{'fd':len(list(Path('/proc/self/fd').iterdir())),'threads':len(list(Path('/proc/self/task').iterdir()))}
E={'state':'PREPARING','commands':[],'parent_before':resource(),'old18_recovery_bytes_exact':True,'sources_before':P['source_sha'],'inherited_before':P['dependencies']}
def save():(O/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def call(label,args,cwd):
 t=time.monotonic()
 with(O/(label+'.log')).open('w')as log:
  p=subprocess.Popen(args,cwd=cwd,stdout=log,stderr=subprocess.STDOUT);rec={'label':label,'argv':args,'cwd':str(cwd),'pid':p.pid};E['commands'].append(rec);save();rc=p.wait()
 rec.update(rc=rc,seconds=time.monotonic()-t,pid_gone=not Path('/proc',str(p.pid)).exists());save();print(label,rc,round(rec['seconds'],3),flush=True)
 if rc:print((O/(label+'.log')).read_text()[-12000:],flush=True)
 assert rc==0,label
 return rec
def compileTU(name):
 rec=next(x for x in P['compile_commands']if x['file'].endswith('/'+name));args=shlex.split(rec['command']);args[args.index('-o')+1]=str(O/(name+'.o'))
 if name=='OnlineRegistry.cpp':args[args.index('-c')+1]=str(W/'services/lobby/src/OnlineRegistry.cpp')
 args+=['-MD','-MF',str(O/(name+'.o.d'))]
 assert '-g'in args and '-fsanitize=undefined'in args and not any(x.startswith('-O')for x in args);call('compile-'+name,args,rec['directory'])
def link(name,kind,core):
 rec=P['links'][kind];args=[str(core)if x.endswith('libarena_lobby_core.a')else x.replace('OUTPUT',str(O)) for x in rec['argv']]
 if kind=='verified':args=[str(O/Path(x).name)if x.endswith('OnlineRegistryRecoveryTest.cpp.o')or x.endswith('VerifiedSessionTest.cpp.o')else x for x in args]
 args[args.index('-o')+1]=str(O/name);args=[x for x in args if not x.startswith('-Wl,-Map=')]+['-Wl,-Map='+str(O/(name+'.map'))]
 call('link-'+name,args,rec['cwd']);m=(O/(name+'.map')).read_text();assert str(core)+'(OnlineRegistry.cpp.o)'in m
 if str(core)!=P['baseline_core']:assert P['baseline_core']+'('not in m and '../../services/lobby/libarena_lobby_core.a('not in m
 return args
def inventory(name):
 p=call('inventory-'+name,[str(O/name),'--gtest_list_tests'],O);text=(O/('inventory-'+name+'.log')).read_text();suite='';names=[]
 for line in text.splitlines():
  if line and not line.startswith(' ')and line.endswith('.'):suite=line.strip()
  elif line.startswith('  '):names.append(suite+line.strip().split(' #')[0])
 return names
def run(name,expected,filters=[]):
 args=[str(O/name),'--gtest_output=xml:'+str(O/(name+'.xml'))]
 if filters:args+=['--gtest_filter='+':'.join(filters)]
 call('run-'+name,args,O);cases=[]
 for x in ET.parse(O/(name+'.xml')).iter('testcase'):
  cases.append({'name':x.attrib['classname']+'.'+x.attrib['name'],'failures':[y.attrib.get('message')for y in x.findall('failure')],'skipped':len(x.findall('skipped'))})
 E[name]={'cases':cases,'count':len(cases)};save();assert not filters or filters==['*OnlineRegistry*.*']or sorted(x['name']for x in cases)==sorted(filters);assert len(cases)==expected and not any(x['failures']or x['skipped']for x in cases)
print('OUTPUT',O,flush=True);save();os.environ['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1'
try:
 for name in ['VerifiedSessionTest.cpp','OnlineRegistryTest.cpp','OnlineRegistryMaintenanceTest.cpp','OnlineRegistryMaintenance.cpp']:compileTU(name)
 shutil.copyfile(P['reuse_recovery_o'],O/'OnlineRegistryRecoveryTest.cpp.o');shutil.copyfile(P['reuse_recovery_dep'],O/'OnlineRegistryRecoveryTest.cpp.o.d');E['same_Test_o_sha']=sha(O/'OnlineRegistryRecoveryTest.cpp.o');assert E['same_Test_o_sha']==P['reuse_recovery_o_sha'];E['reused_first_test_o']=P['reuse_recovery_o']
 link('baseline-new2','verified',Path(P['baseline_core']));run('baseline-new2',2,P['new_tests'])
 compileTU('OnlineRegistry.cpp');core=O/'libarena_lobby_core.a';shutil.copyfile(P['baseline_core'],core)
 members=subprocess.check_output(['ar','t',P['baseline_core']],text=True).splitlines();assert members.count('OnlineRegistry.cpp.o')==1
 unchanged={n:subprocess.check_output(['ar','p',P['baseline_core'],n])for n in members if n!='OnlineRegistry.cpp.o'}
 call('replace-registry',['ar','r',str(core),str(O/'OnlineRegistry.cpp.o')],O);call('index-core',['ranlib',str(core)],O)
 assert subprocess.check_output(['ar','t',str(core)],text=True).splitlines()==members
 assert all(subprocess.check_output(['ar','p',str(core),n])==v for n,v in unchanged.items())
 assert subprocess.check_output(['ar','p',str(core),'OnlineRegistry.cpp.o'])==(O/'OnlineRegistry.cpp.o').read_bytes()
 E['untouched_core_members']={n:hashlib.sha256(v).hexdigest()for n,v in unchanged.items()};E['archive']=str(core);E['archive_sha']=sha(core)
 link('registry27','verified',core);names=inventory('registry27');assert sorted(names)==sorted(P['expected_registry_names']);E['registry_inventory']=names;run('registry27',27)
 link('presence-maintenance39','auth-registry',core);authnames=inventory('presence-maintenance39');assert sorted(authnames)==sorted(P['expected_presence_names']);E['presence_inventory']=authnames;run('presence-maintenance39',39,['*OnlineRegistry*.*'])
 link('AH65','AH65',core);ahnames=inventory('AH65');assert sorted(ahnames)==sorted(P['expected_AH_names']);E['AH_inventory']=ahnames;run('AH65',65)
 link('Co33','Co33',core);conames=inventory('Co33');assert sorted(conames)==sorted(P['expected_Co_names']);E['Co_inventory']=conames;run('Co33',33)
 E['state']='BASELINE_NEW2_AND_CANDIDATE_164_PASS'
except Exception as ex:E.update(state='FAILURE_PRESERVED',error=repr(ex));(O/'error.log').write_text(traceback.format_exc())
finally:
 E['sources_after']={n:sha(W/n)for n in P['source_sha']};E['sources_unchanged']=E['sources_after']==P['source_sha'];E['inherited_after']={n:sha(n)for n in P['dependencies']};E['inherited_unchanged']=E['inherited_after']==P['dependencies'];E['primary_sources_unchanged']=all(sha(R/n)==h for n,h in P['primary_source_sha'].items());E['recovery_compile_dependencies_unchanged']=all(sha(n)==h for n,h in P['recovery_compile_dependencies'].items());E['extra_sources_unchanged']=all(sha(n)==h for n,h in P['unmodified_extra_source_sha'].items());E['parent_after']=resource();E['all_children_gone']=all(x.get('pid_gone',False)for x in E['commands'])
 if(O/'OnlineRegistryRecoveryTest.cpp.o').exists():E['same_Test_o_sha_after']=sha(O/'OnlineRegistryRecoveryTest.cpp.o')
 if E['state']=='BASELINE_NEW2_AND_CANDIDATE_164_PASS'and not(E['sources_unchanged']and E['inherited_unchanged']and E['primary_sources_unchanged']and E['recovery_compile_dependencies_unchanged']and E['extra_sources_unchanged']and E['parent_before']==E['parent_after']and E['all_children_gone']and E['same_Test_o_sha']==E['same_Test_o_sha_after']):E.update(state='FAILURE_PRESERVED',error='source/resource stability failed')
 save()
print(json.dumps({'state':E['state'],'out':str(O),'error':E.get('error')}),flush=True)
raise SystemExit(0 if E['state']=='BASELINE_NEW2_AND_CANDIDATE_164_PASS'else 1)

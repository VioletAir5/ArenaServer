from pathlib import Path
import subprocess,json,hashlib,os,datetime,shlex,xml.etree.ElementTree as ET,re,sys,resource
root=Path(__file__).resolve().parents[2];cache=Path(__file__).resolve().parent
out=cache/('normal-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'-cross-components');out.mkdir()
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
owned=['services/lobby/include/lobby/LobbyAuthority.h','services/lobby/src/LobbyAuthority.cpp','tests/lobby/LobbyAuthorityTest.cpp','services/lobby/include/lobby/ReplayArchiver.h','services/lobby/src/ReplayArchiver.cpp','services/lobby/CMakeLists.txt','tests/lobby/CMakeLists.txt']
meta={'pid':os.getpid(),'forced':False,'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'owned_before':{p:sha(root/p) for p in owned},'commands':[]}
for p in owned:
 f=out/'source'/p;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes((root/p).read_bytes())
targets={'arena_lobby_authority_tests':('LobbyAuthorityTest.cpp',49),'arena_lobby_archive_view_tests':('ReplayArchiveViewTest.cpp',23),'arena_lobby_replay_tests':('ReplayArchiveTest.cpp',14),'arena_room_migration_tests':('RoomMigrationTest.cpp',33),'arena_room_archive_migration_tests':('RoomArchiveMigrationTest.cpp',22),'arena_lobby_replay_store_tests':('ReplayArchiveStoreTest.cpp',19)}
expected={}
for target,(source,count) in targets.items():
 names={a+'.'+b for a,b in re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)',(root/'tests/lobby'/source).read_text())}
 assert len(names)==count,(target,len(names),count)
 expected[target]=names
assert sum(len(v) for v in expected.values())==160
meta['source_case_counts']={k:len(v) for k,v in expected.items()}
def disable_core():resource.setrlimit(resource.RLIMIT_CORE,(0,0))
def run(cmd,name):
 print(json.dumps({'running':name,'cmd':cmd if name!='ctest' else cmd[:4]+['<exact 160 registered names>'],'evidence':str(out)}),flush=True)
 with (out/(name+'.log')).open('w') as log:
  p=subprocess.Popen(cmd,cwd=root,stdout=log,stderr=subprocess.STDOUT,preexec_fn=disable_core,env=os.environ|{'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'});meta['commands'].append({'name':name,'cmd':cmd,'pid':p.pid});(out/'meta.json').write_text(json.dumps(meta,indent=2));rc=p.wait()
 meta['commands'][-1]['rc']=rc;(out/'meta.json').write_text(json.dumps(meta,indent=2));print(json.dumps({'terminal':name,'rc':rc}),flush=True);return rc
rc=run(['cmake','--build','build','--target',*targets,'-j2','--verbose'],'build')
if rc:print((out/'build.log').read_text()[-22000:],flush=True);raise SystemExit(rc)
entries=[];deps={}
for e in json.loads((root/'build/compile_commands.json').read_text()):
 t=shlex.split(e['command']);obj=Path(e['directory'])/t[t.index('-o')+1]
 if not obj.exists():continue
 item={'source':e['file'],'source_sha':sha(e['file']),'object':str(obj),'object_sha':sha(obj),'command':e['command']}
 d=Path(str(obj)+'.d')
 if d.exists():
  for v in shlex.split(d.read_text().replace('\\\n',' ').split(':',1)[1]):
   p=Path(v);p=p if p.is_absolute() else Path(e['directory'])/p
   if p.is_file():deps[str(p)]=sha(p)
 entries.append(item)
binaries=[root/'build/tests/lobby'/target for target in targets]+[root/'build/services/lobby/arena_replay_export']
external={}
for binary in binaries:
 assert run(['ldd',str(binary)],'ldd-'+binary.name)==0
 for line in (out/('ldd-'+binary.name+'.log')).read_text().splitlines():
  for v in line.split():
   if v.startswith('/') and Path(v).is_file():external[v]=sha(v)
audit={'compiled_tus':entries,'dependencies_before':deps,'archives_before':{str(p):sha(p) for p in (root/'build').rglob('*.a')},'external_before':external,'binaries_before':{str(p):sha(p) for p in binaries},'actual_compile_mapping':[]}
log=(out/'build.log').read_text()
for e in entries:
 lines=[line for line in log.splitlines() if '/usr/bin/g++-15 ' in line and '-c '+e['source'] in line]
 if lines:audit['actual_compile_mapping'].append({'source':e['source'],'source_sha':e['source_sha'],'object':e['object'],'object_sha':e['object_sha'],'actual_commands':lines})
previous=Path(sys.argv[1]);prior=json.loads(previous.read_text());audit['inherited_audit']=str(previous)
inherited={e['source']:e for e in prior['compiled_tus']}
for e in entries:
 if any(v['source']==e['source'] for v in audit['actual_compile_mapping']):continue
 old=inherited.get(e['source']);assert old and old['source_sha']==e['source_sha'] and old['object_sha']==e['object_sha'],e['source']
(out/'scope-audit.json').write_text(json.dumps(audit,indent=2))
assert run(['ctest','--test-dir','build','-N','--show-only=json-v1'],'registered')==0
registered=[v for v in json.loads((out/'registered.log').read_text())['tests'] if v.get('command') and Path(v['command'][0]).name in targets]
for target,names in expected.items():assert {v['name'] for v in registered if Path(v['command'][0]).name==target}==names,target
meta['registered']=[v['name'] for v in registered];assert len(registered)==len(set(meta['registered']))==160
regex='^('+'|'.join(re.escape(v) for v in meta['registered'])+')$'
rc=run(['ctest','--test-dir','build','-R',regex,'--output-on-failure','--output-junit',str(out/'junit.xml'),'-j1'],'ctest')
x=ET.parse(out/'junit.xml').getroot();cases=x.findall('.//testcase');meta.update({'tests':len(cases),'failures':len(x.findall('.//failure')),'skips':len(x.findall('.//skipped')),'owned_after':{p:sha(root/p) for p in owned}})
audit.update({'objects_after':{i['object']:sha(i['object']) for i in entries},'dependencies_after':{p:sha(p) for p in deps},'archives_after':{p:sha(p) for p in audit['archives_before']},'external_after':{p:sha(p) for p in external},'binaries_after':{str(p):sha(p) for p in binaries}})
assert meta['owned_before']==meta['owned_after'];assert audit['dependencies_before']==audit['dependencies_after'];assert audit['archives_before']==audit['archives_after'];assert audit['external_before']==audit['external_after'];assert audit['binaries_before']==audit['binaries_after'];assert all(i['object_sha']==audit['objects_after'][i['object']] for i in entries);assert len(cases)==160 and not meta['skips'];assert {v.get('name') for v in cases}==set(meta['registered'])
(out/'meta.json').write_text(json.dumps(meta,indent=2));(out/'scope-audit.json').write_text(json.dumps(audit,indent=2));print(json.dumps({'evidence':str(out),'tests':meta['tests'],'failures':meta['failures'],'rc':rc,'forced':False,'source_objects_libraries_stable':True}),flush=True)
assert rc==0 and meta['failures']==0
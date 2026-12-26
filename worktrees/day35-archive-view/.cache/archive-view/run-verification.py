from pathlib import Path
import subprocess,json,hashlib,os,datetime,shlex,xml.etree.ElementTree as ET,re,sys
root=Path(__file__).resolve().parents[2]
label=sys.argv[1] if len(sys.argv)>1 else 'green'
out=root/'.cache/archive-view'/('normal-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+label);out.mkdir()
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
owned=['services/lobby/include/lobby/ReplayArchive.h','services/lobby/include/lobby/ReplayArchiveView.h','services/lobby/src/ReplayArchive.cpp','services/lobby/src/ReplayArchiveView.cpp','services/lobby/src/ReplayArchiveDetail.h','services/lobby/tools/ReplayExport.cpp','tests/lobby/ReplayArchiveViewTest.cpp','services/lobby/CMakeLists.txt','tests/lobby/CMakeLists.txt']
meta={'pid':os.getpid(),'forced':False,'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'owned_before':{p:sha(root/p) for p in owned},'commands':[]}
for p in owned:
 f=out/'source'/p;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes((root/p).read_bytes())
def run(cmd,name):
 print(json.dumps({'running':name,'cmd':cmd,'evidence':str(out)}),flush=True)
 with (out/(name+'.log')).open('w') as log:
  p=subprocess.Popen(cmd,cwd=root,stdout=log,stderr=subprocess.STDOUT,env=os.environ|{'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'});meta['commands'].append({'name':name,'cmd':cmd,'pid':p.pid});(out/'meta.json').write_text(json.dumps(meta,indent=2));rc=p.wait()
 meta['commands'][-1]['rc']=rc;(out/'meta.json').write_text(json.dumps(meta,indent=2));print(json.dumps({'terminal':name,'rc':rc}),flush=True);return rc
args=['cmake','--preset','gcc15','-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST=/home/wzt/ArenaServer/build/_deps/googletest-src','-DARENA_ENABLE_RPC_TESTS=ON','-DARENA_ENABLE_POSTGRES_TESTS=ON','-DARENA_POSTGRES_BIN=/home/wzt/ArenaServer/.cache/postgresql14/root/usr/lib/postgresql/14/bin','-DARENA_POSTGRES_SHARE=/home/wzt/ArenaServer/.cache/postgresql14/root/usr/share/postgresql/14','-DARENA_POSTGRES_TEST_PYTHON=/home/wzt/ArenaServer/.cache/storage-venv/bin/python','-DARENA_RUNTIME_TEST_PYTHON=/home/wzt/ArenaServer/.cache/storage-venv/bin/python']
targets=['arena_lobby_archive_view_tests','arena_lobby_replay_tests','arena_lobby_replay_store_tests','arena_room_migration_tests','arena_room_archive_migration_tests']
if label in ['fallback-red','core7-green']: targets=targets[:1]
for name,cmd in [('configure',args),('build',['cmake','--build','build','--target',*targets,'-j2','--verbose'])]:
 rc=run(cmd,name)
 if rc: print((out/(name+'.log')).read_text()[-16000:],flush=True);raise SystemExit(rc)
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
binaries=[root/'build/tests/lobby'/v for v in targets]+[root/'build/services/lobby/arena_replay_export']
external={}
for binary in binaries:
 assert run(['ldd',str(binary)],'ldd-'+binary.name)==0
 for line in (out/('ldd-'+binary.name+'.log')).read_text().splitlines():
  for v in line.split():
   if v.startswith('/') and Path(v).is_file():external[v]=sha(v)
audit={'compiled_tus':entries,'dependencies_before':deps,'archives_before':{str(p):sha(p) for p in (root/'build').rglob('*.a')},'external_before':external,'binaries_before':{str(p):sha(p) for p in binaries},'actual_compile_mapping':[]}
log=(out/'build.log').read_text()
for rel in ['services/lobby/src/ReplayArchiveView.cpp','services/lobby/src/ReplayArchive.cpp','services/lobby/tools/ReplayExport.cpp','tests/lobby/ReplayArchiveViewTest.cpp']:
 lines=[line for line in log.splitlines() if '/usr/bin/g++-15 ' in line and '-c '+str(root/rel) in line]
 audit['actual_compile_mapping'].append({'source':rel,'source_sha':sha(root/rel),'actual_commands':lines})
# Changed source-to-object commands are mandatory on the first application;
# an unchanged regression rerun may explicitly inherit the earlier audit.
if label=='fallback-red':
 assert all(v['actual_commands'] for v in audit['actual_compile_mapping']),audit['actual_compile_mapping']
else:
 assert len(sys.argv)>2, 'Supply the preceding source/object audit, not an undocumented override'
 previous=Path(sys.argv[2]);prior=json.loads(previous.read_text())
 audit['inherited_audit']=str(previous)
 inherited={e['source']:e for e in prior['compiled_tus']}
 for item in entries:
  mapped=next((v for v in audit['actual_compile_mapping'] if str(root/v['source'])==item['source']),None)
  if mapped and mapped['actual_commands']:continue
  old=inherited.get(item['source'])
  if old is not None:assert old['source_sha']==item['source_sha'] and old['object_sha']==item['object_sha'],item['source']
 if label=='core7-green':
  assert audit['actual_compile_mapping'][0]['actual_commands'], 'Fixed Reader must be recompiled'
(out/'scope-audit.json').write_text(json.dumps(audit,indent=2))
assert run(['ctest','--test-dir','build','-N','--show-only=json-v1'],'registered')==0
registered=json.loads((out/'registered.log').read_text())['tests']
expected={'arena_lobby_archive_view_tests':23,'arena_lobby_replay_tests':14,'arena_lobby_replay_store_tests':19,'arena_room_migration_tests':33,'arena_room_archive_migration_tests':13}
selected=[v for v in registered if v.get('command') and Path(v['command'][0]).name in targets]
for target in targets:
 actual=[v for v in selected if Path(v['command'][0]).name==target]
 assert len(actual)==expected[target],(target,len(actual),expected[target])
if label=='fallback-red':selected=[v for v in selected if v['name']=='ReplayArchiveViewTest.AllocationFailureFallbackDoesNotAllocateOrLoseAcceptedCompletion']
if label=='core7-green':
 names={'RealPackWalAndManifestPreserveEveryOrderedInputAndExportByte','SharedPackReadsOncePerPassForSixtyFourCanonicalRooms','UnpublishedGroupCannotEnterCanonicalHistoryOrFailInnerReplay','MultiPackChainsReuseMetadataAndPreserveRoomOrdering','UnrelatedRevisionAdvanceReusesViewButAnyHeadChangeFails','TruncatedFileNeverIssuesAView','StopDrainsHeldPhysicalReadBeforeCompletingCancellationOnce'}
 selected=[v for v in selected if v['name'].split('.',1)[1] in names]
 assert len(selected)==7
meta['registered']=[v['name'] for v in selected];assert len(meta['registered'])==len(set(meta['registered']))
regex='^('+'|'.join(re.escape(v) for v in meta['registered'])+')$'
rc=run(['ctest','--test-dir','build','-R',regex,'--output-on-failure','--output-junit',str(out/'junit.xml'),'-j1'],'ctest')
x=ET.parse(out/'junit.xml').getroot();cases=x.findall('.//testcase');meta.update({'tests':len(cases),'failures':len(x.findall('.//failure')),'skips':len(x.findall('.//skipped')),'owned_after':{p:sha(root/p) for p in owned}})
audit.update({'objects_after':{i['object']:sha(i['object']) for i in entries},'dependencies_after':{p:sha(p) for p in deps},'archives_after':{p:sha(p) for p in audit['archives_before']},'external_after':{p:sha(p) for p in external},'binaries_after':{str(p):sha(p) for p in binaries}})
assert meta['owned_before']==meta['owned_after'];assert audit['dependencies_before']==audit['dependencies_after'];assert audit['archives_before']==audit['archives_after'];assert audit['external_before']==audit['external_after'];assert audit['binaries_before']==audit['binaries_after'];assert all(i['object_sha']==audit['objects_after'][i['object']] for i in entries);assert len(cases)==len(selected) and not meta['skips'];assert {v.get('name') for v in cases}==set(meta['registered'])
(out/'meta.json').write_text(json.dumps(meta,indent=2));(out/'scope-audit.json').write_text(json.dumps(audit,indent=2));print(json.dumps({'evidence':str(out),'tests':meta['tests'],'failures':meta['failures'],'rc':rc,'forced':False,'source_objects_libraries_stable':True}),flush=True)
if label=='fallback-red':
 faultlog=(out/'ctest.log').read_text()
 assert rc!=0 and meta['failures']==1
 assert faultlog.count('[TEST-FAULT] copyHeads allocation rejected')==1
 assert faultlog.count('[TEST-FAULT] fallback allocation rejected')==1
 assert 'Subprocess aborted' in faultlog or 'terminate called' in faultlog
else:assert rc==0 and meta['failures']==0
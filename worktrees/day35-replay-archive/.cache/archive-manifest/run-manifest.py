import os,sys,json,hashlib,subprocess,pathlib,datetime,shlex,xml.etree.ElementTree as ET
root=pathlib.Path(__file__).resolve().parents[2];phase=sys.argv[1]
out=root/'.cache/archive-manifest'/('normal-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+phase);out.mkdir(parents=True)
owned=['services/lobby/include/lobby/RoomDirectory.h','services/lobby/include/lobby/RoomMigration.h','services/lobby/src/RoomDirectory.cpp','services/lobby/src/RoomMigration.cpp','services/lobby/proto/lobby_state.proto','tests/lobby/RoomArchiveMigrationTest.cpp','services/lobby/CMakeLists.txt','tests/lobby/CMakeLists.txt','services/lobby/include/lobby/ReplayArchiveStore.h','services/lobby/src/ReplayArchiveStore.cpp','tests/lobby/ReplayArchiveStoreTest.cpp']
def sha(p):return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def snap():return {p:sha(root/p) for p in owned}
meta={'phase':phase,'pid':os.getpid(),'root':str(root),'forced':False,'owned_before':snap(),'commands':[]}
for p in owned:
 d=out/'source'/p;d.parent.mkdir(parents=True,exist_ok=True);d.write_bytes((root/p).read_bytes())
def run(args,name):
 print(json.dumps({'running':name,'args':args,'out':str(out)}),flush=True)
 with (out/(name+'.log')).open('w') as log:
  proc=subprocess.Popen(args,cwd=root,stdout=log,stderr=subprocess.STDOUT,env=os.environ|{'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'})
  meta['commands'].append({'name':name,'args':args,'pid':proc.pid});(out/'meta.json').write_text(json.dumps(meta,indent=2));rc=proc.wait()
 meta['commands'][-1]['rc']=rc;(out/'meta.json').write_text(json.dumps(meta,indent=2));print(json.dumps({'terminal':name,'rc':rc}),flush=True)
 return rc
targets=['arena_room_archive_migration_tests'] if phase=='red' else ['arena_room_archive_migration_tests','arena_lobby_replay_store_tests','arena_room_migration_tests','arena_lobby_replay_tests']
rc=run(['cmake','--preset','gcc15'],'configure')
if rc:
 print((out/'configure.log').read_text()[-12000:],flush=True);raise SystemExit(rc)
rc=run(['cmake','--build','build','--target',*targets,'-j2','--verbose'],'build')
if rc:
 print((out/'build.log').read_text()[-15000:],flush=True);raise SystemExit(rc)
if phase!='red':
 source=root/'services/lobby/src/RoomMigration.cpp';obj=root/'build/services/lobby/CMakeFiles/arena_lobby_migration.dir/src/RoomMigration.cpp.o'
 red_a=json.loads((root/'.cache/archive-manifest/normal-20261104-222508-red/scope-audit.json').read_text())
 red_obj=next(x['object_sha'] for x in red_a['compiled_tus'] if x['source'].endswith('/RoomMigration.cpp'))
 mapping={'source_sha':sha(source),'object_sha':sha(obj),'old_red_object_sha':red_obj,'source_mtime_ns':source.stat().st_mtime_ns,'object_mtime_ns':obj.stat().st_mtime_ns,'build_log_has_changed_tu_compile':'Building CXX object services/lobby/CMakeFiles/arena_lobby_migration.dir/src/RoomMigration.cpp.o' in (out/'build.log').read_text()}
 assert mapping['object_sha']!=red_obj,mapping
 assert mapping['object_mtime_ns']>=mapping['source_mtime_ns'],mapping
 (out/'changed-source-mapping.json').write_text(json.dumps(mapping,indent=2))
entries=[];deps={}
for entry in json.loads((root/'build/compile_commands.json').read_text()):
 tokens=shlex.split(entry['command']);obj=pathlib.Path(entry['directory'])/tokens[tokens.index('-o')+1]
 if not obj.exists():continue
 source=pathlib.Path(entry['file']);item={'source':str(source),'source_sha':sha(source),'object':str(obj),'object_sha':sha(obj),'command':entry['command']}
 dep=pathlib.Path(str(obj)+'.d')
 if dep.exists():
  item['dependencies']=[]
  for value in shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1]):
   f=pathlib.Path(value)
   if not f.is_absolute():f=pathlib.Path(entry['directory'])/f
   if f.is_file():deps[str(f)]=sha(f);item['dependencies'].append(str(f))
 entries.append(item)
a={'compiled_tus':entries,'count':len(entries),'dependency_sha_before':deps,'static_libraries_before':{str(p):sha(p) for p in (root/'build').rglob('*.a')},'binaries_before':{},'links':{},'external_so_before':{}}
for target in targets:
 binary=root/'build/tests/lobby'/target;a['binaries_before'][str(binary)]=sha(binary)
 a['links'][target]=(root/'build/tests/lobby/CMakeFiles'/(target+'.dir')/'link.txt').read_text()
 assert run(['ldd',str(binary)],'ldd-'+target)==0
 for line in (out/('ldd-'+target+'.log')).read_text().splitlines():
  for token in line.split():
   if token.startswith('/') and pathlib.Path(token).is_file():a['external_so_before'][token]=sha(token)
(out/'scope-audit.json').write_text(json.dumps(a,indent=2))
pattern='^RoomArchiveMigrationTest\\.RealWalAckPublishesHeadAndDeletesOnlyStrictlyOlderExactKeys$' if phase=='red' else '^(RoomArchiveMigrationTest|ReplayArchiveStoreTest|RoomMigrationTest|ReplayArchiveTest)\\.'
assert run(['ctest','--test-dir','build','-N','-R',pattern,'--show-only=json-v1'],'registered')==0
registered=json.loads((out/'registered.log').read_text())['tests'];meta['registered']=[t['name'] for t in registered]
assert len(registered)==len(set(meta['registered']))
if phase=='red':assert len(registered)==1
else:
 counts={}
 for t in registered:counts[t['name'].split('.')[0]]=counts.get(t['name'].split('.')[0],0)+1
 assert counts['RoomArchiveMigrationTest']==13 and counts['ReplayArchiveStoreTest']==19,counts
 meta['groups']=counts
rc=run(['ctest','--test-dir','build','-R',pattern,'--output-on-failure','--output-junit',str(out/'junit.xml'),'-j1'],'ctest')
xml=ET.parse(out/'junit.xml').getroot();cases=xml.findall('.//testcase')
meta.update({'owned_after':snap(),'tests':len(cases),'failures':len(xml.findall('.//failure')),'skips':len(xml.findall('.//skipped')),'time_sum_seconds':sum(float(t.get('time','0')) for t in cases)})
a['dependency_sha_after']={p:sha(p) for p in deps};a['objects_after']={i['object']:sha(i['object']) for i in entries};a['static_libraries_after']={p:sha(p) for p in a['static_libraries_before']};a['binaries_after']={p:sha(p) for p in a['binaries_before']};a['external_so_after']={p:sha(p) for p in a['external_so_before']}
assert meta['owned_before']==meta['owned_after'];assert a['dependency_sha_before']==a['dependency_sha_after'];assert a['static_libraries_before']==a['static_libraries_after'];assert a['binaries_before']==a['binaries_after'];assert a['external_so_before']==a['external_so_after'];assert all(i['object_sha']==a['objects_after'][i['object']] for i in entries)
assert {t.get('name') for t in cases}==set(meta['registered']);assert not meta['skips']
(out/'meta.json').write_text(json.dumps(meta,indent=2));(out/'scope-audit.json').write_text(json.dumps(a,indent=2))
print(json.dumps({'evidence':str(out),'rc':rc,'tests':meta['tests'],'failures':meta['failures'],'skips':meta['skips'],'groups':meta.get('groups'),'source_objects_libraries_stable':True}),flush=True)
if phase=='red':assert rc==8 and meta['failures']==1
else:assert rc==0 and not meta['failures']
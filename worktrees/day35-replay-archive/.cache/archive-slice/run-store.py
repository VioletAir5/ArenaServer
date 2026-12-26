import os,sys,json,hashlib,subprocess,pathlib,datetime,shlex,xml.etree.ElementTree as ET
root=pathlib.Path(__file__).resolve().parents[2]
phase=sys.argv[1]
out=root/'.cache/archive-slice'/('normal-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+phase)
out.mkdir(parents=True)
owned=['services/lobby/include/lobby/ReplayArchiveStore.h','services/lobby/src/ReplayArchiveStore.cpp','tests/lobby/ReplayArchiveStoreTest.cpp','services/lobby/CMakeLists.txt','tests/lobby/CMakeLists.txt']
def sha(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def snap(): return {p:sha(root/p) for p in owned}
meta={'phase':phase,'pid':os.getpid(),'root':str(root),'forced':False,'owned_before':snap(),'commands':[]}
(out/'meta.json').write_text(json.dumps(meta,indent=2))
for p in owned:
 d=out/'source'/p;d.parent.mkdir(parents=True,exist_ok=True);d.write_bytes((root/p).read_bytes())
def run(args,name,allowed=(0,)):
 print(json.dumps({'running':name,'args':args,'out':str(out)}),flush=True)
 with (out/(name+'.log')).open('w') as log:
  proc=subprocess.Popen(args,cwd=root,stdout=log,stderr=subprocess.STDOUT,env=os.environ|{'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'})
  meta['commands'].append({'name':name,'args':args,'pid':proc.pid});(out/'meta.json').write_text(json.dumps(meta,indent=2));rc=proc.wait()
 meta['commands'][-1]['rc']=rc
 (out/'meta.json').write_text(json.dumps(meta,indent=2))
 print(json.dumps({'terminal':name,'rc':rc}),flush=True)
 if rc not in allowed:
  print((out/(name+'.log')).read_text()[-14000:],flush=True);raise SystemExit(rc or 1)
 return rc
if phase=='red':
 run(['cmake','--preset','gcc15','-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST=/home/wzt/ArenaServer/build/_deps/googletest-src','-DARENA_ENABLE_RPC_TESTS=ON','-DARENA_ENABLE_POSTGRES_TESTS=ON','-DARENA_POSTGRES_BIN=/home/wzt/ArenaServer/.cache/postgresql14/root/usr/lib/postgresql/14/bin','-DARENA_POSTGRES_SHARE=/home/wzt/ArenaServer/.cache/postgresql14/root/usr/share/postgresql/14','-DARENA_POSTGRES_TEST_PYTHON=/home/wzt/ArenaServer/.cache/storage-venv/bin/python','-DARENA_RUNTIME_TEST_PYTHON=/home/wzt/ArenaServer/.cache/storage-venv/bin/python'],'configure')
run(['cmake','--build','build','--target','arena_lobby_replay_store_tests','-j2'],'build')
# This fresh build contains only the selected executable closure; record every actual compiled TU/object/header.
entries=[];deps={}
for entry in json.loads((root/'build/compile_commands.json').read_text()):
 tokens=shlex.split(entry['command']);obj=pathlib.Path(entry['directory'])/tokens[tokens.index('-o')+1]
 if not obj.exists():continue
 source=pathlib.Path(entry['file']);item={'source':str(source),'source_sha':sha(source),'object':str(obj),'object_sha':sha(obj),'command':entry['command']}
 dep=pathlib.Path(str(obj)+'.d')
 if dep.exists():
  files=shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1]);item['dependencies']=[]
  for value in files:
   f=pathlib.Path(value)
   if not f.is_absolute():f=pathlib.Path(entry['directory'])/f
   if f.is_file():deps[str(f)]=sha(f);item['dependencies'].append(str(f))
 entries.append(item)
libsha={str(p):sha(p) for p in (root/'build').rglob('*.a')}
binary=root/'build/tests/lobby/arena_lobby_replay_store_tests'
link=root/'build/tests/lobby/CMakeFiles/arena_lobby_replay_store_tests.dir/link.txt'
run(['ldd',str(binary)],'ldd')
external={}
for line in (out/'ldd.log').read_text().splitlines():
 for token in line.split():
  if token.startswith('/') and pathlib.Path(token).is_file():external[token]=sha(token)
audit={'translation_units':entries,'actual_tu_count':len(entries),'dependency_sha_before':deps,'static_libraries':libsha,'external_shared_libraries_uninstrumented':external,'binary_sha_before':sha(binary),'link_command':link.read_text()}
(out/'scope-audit.json').write_text(json.dumps(audit,indent=2))
pattern='^ReplayArchiveStoreTest\\.'
if phase=='red':pattern+='DurableRoundTripPreservesExactBinaryRecordsAndPreviousReference$'
if phase=='queue-red':pattern+='RejectedQueueAllocationReleasesPayloadWithoutOwnerPump$'
if phase=='audit-red':pattern+='(ReceiptIsScopedToOpenInstanceAndDirectory|DuplicateReadAllocationFailureIsCapacityAndDoesNotQuarantine)$'
run(['ctest','--test-dir','build','-N','-R',pattern,'--show-only=json-v1'],'registered')
registered=json.loads((out/'registered.log').read_text())['tests'];expected=1 if phase in ('red','queue-red') else (2 if phase=='audit-red' else int(os.getenv('ARENA_STORE_CASES','17')))
assert len(registered)==expected,(len(registered),expected)
rc=run(['ctest','--test-dir','build','-R',pattern,'--output-on-failure','--output-junit',str(out/'junit.xml'),'-j1'],'ctest',(8,) if phase in ('red','audit-red','queue-red') else (0,))
tree=ET.parse(out/'junit.xml').getroot();cases=tree.findall('.//testcase')
meta.update({'owned_after':snap(),'test_count':len(cases),'failures':len(tree.findall('.//failure')),'skipped':len(tree.findall('.//skipped')),'registered':[t['name'] for t in registered]})
audit['dependency_sha_after']={p:sha(p) for p in deps};audit['static_libraries_after']={p:sha(p) for p in libsha};audit['external_sha_after']={p:sha(p) for p in external};audit['binary_sha_after']=sha(binary)
assert meta['owned_before']==meta['owned_after'];assert audit['dependency_sha_before']==audit['dependency_sha_after'];assert audit['static_libraries']==audit['static_libraries_after'];assert audit['binary_sha_before']==audit['binary_sha_after']
assert len(cases)==expected and not meta['skipped']
assert meta['failures']==(expected if phase in ('red','audit-red','queue-red') else 0)
(out/'scope-audit.json').write_text(json.dumps(audit,indent=2));(out/'meta.json').write_text(json.dumps(meta,indent=2))
print(json.dumps({'evidence':str(out),'tests':len(cases),'failures':meta['failures'],'compiled_tus':len(entries),'source_stable':True}),flush=True)
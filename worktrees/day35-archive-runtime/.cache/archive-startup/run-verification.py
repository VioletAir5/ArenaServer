from pathlib import Path
import subprocess,json,hashlib,os,datetime,shlex,xml.etree.ElementTree as ET,re,sys,resource
root=Path(__file__).resolve().parents[2];cache=Path(__file__).resolve().parent
label=sys.argv[1];assert label in ['red-first','bad-duplicate','bad-sparse','green-new','green-all']
out=cache/('normal-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+label);out.mkdir()
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
owned=['services/lobby/include/lobby/LobbyAuthority.h','services/lobby/src/LobbyAuthority.cpp','tests/lobby/LobbyAuthorityTest.cpp','services/lobby/include/lobby/ReplayArchiver.h','services/lobby/src/ReplayArchiver.cpp','services/lobby/CMakeLists.txt','tests/lobby/CMakeLists.txt']
meta={'pid':os.getpid(),'forced':False,'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'owned_before':{p:sha(root/p) for p in owned},'commands':[]}
for p in owned:
 f=out/'source'/p;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes((root/p).read_bytes())
pattern=r'TEST_F\s*\(\s*LobbyAuthorityTest\s*,\s*(\w+)\s*\)'
old=set(re.findall(pattern,(cache/'LobbyAuthorityTest.cpp.baseline').read_text()))
new=set(re.findall(pattern,(root/'tests/lobby/LobbyAuthorityTest.cpp').read_text()))-old
assert len(new)==16,(len(new),new)
def disable_core():resource.setrlimit(resource.RLIMIT_CORE,(0,0))
def run(cmd,name):
 print(json.dumps({'running':name,'cmd':cmd,'evidence':str(out)}),flush=True)
 with (out/(name+'.log')).open('w') as log:
  p=subprocess.Popen(cmd,cwd=root,stdout=log,stderr=subprocess.STDOUT,preexec_fn=disable_core,env=os.environ|{'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'});meta['commands'].append({'name':name,'cmd':cmd,'pid':p.pid});(out/'meta.json').write_text(json.dumps(meta,indent=2));rc=p.wait()
 meta['commands'][-1]['rc']=rc;(out/'meta.json').write_text(json.dumps(meta,indent=2));print(json.dumps({'terminal':name,'rc':rc}),flush=True);return rc
args=['cmake','--preset','gcc15','-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST=/home/wzt/ArenaServer/build/_deps/googletest-src','-DARENA_ENABLE_RPC_TESTS=ON','-DARENA_ENABLE_POSTGRES_TESTS=ON','-DARENA_POSTGRES_BIN=/home/wzt/ArenaServer/.cache/postgresql14/root/usr/lib/postgresql/14/bin','-DARENA_POSTGRES_SHARE=/home/wzt/ArenaServer/.cache/postgresql14/root/usr/share/postgresql/14','-DARENA_POSTGRES_TEST_PYTHON=/home/wzt/ArenaServer/.cache/storage-venv/bin/python','-DARENA_RUNTIME_TEST_PYTHON=/home/wzt/ArenaServer/.cache/storage-venv/bin/python']
for name,cmd in [('configure',args),('build',['cmake','--build','build','--target','arena_lobby_authority_tests','-j2','--verbose'])]:
 rc=run(cmd,name)
 if rc: print((out/(name+'.log')).read_text()[-22000:],flush=True);raise SystemExit(rc)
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
binary=root/'build/tests/lobby/arena_lobby_authority_tests';assert run(['ldd',str(binary)],'ldd')==0
external={v:sha(v) for line in (out/'ldd.log').read_text().splitlines() for v in line.split() if v.startswith('/') and Path(v).is_file()}
audit={'compiled_tus':entries,'dependencies_before':deps,'archives_before':{str(p):sha(p) for p in (root/'build').rglob('*.a')},'external_before':external,'binary_before':sha(binary),'actual_compile_mapping':[]}
log=(out/'build.log').read_text()
for e in entries:
 lines=[line for line in log.splitlines() if '/usr/bin/g++-15 ' in line and '-c '+e['source'] in line]
 if lines:audit['actual_compile_mapping'].append({'source':e['source'],'source_sha':e['source_sha'],'object':e['object'],'object_sha':e['object_sha'],'actual_commands':lines})
if label=='red-first':
 assert all(any(v['source']==str(root/p) for v in audit['actual_compile_mapping']) for p in ['services/lobby/src/LobbyAuthority.cpp','services/lobby/src/ReplayArchiver.cpp','tests/lobby/LobbyAuthorityTest.cpp'])
else:
 assert len(sys.argv)>2,'Supply preceding actual source/object audit'
 previous=Path(sys.argv[2]);prior=json.loads(previous.read_text());audit['inherited_audit']=str(previous)
 inherited={e['source']:e for e in prior['compiled_tus']}
 for e in entries:
  if any(v['source']==e['source'] for v in audit['actual_compile_mapping']):continue
  oldentry=inherited.get(e['source']);assert oldentry and oldentry['source_sha']==e['source_sha'] and oldentry['object_sha']==e['object_sha'],e['source']
(out/'scope-audit.json').write_text(json.dumps(audit,indent=2))
assert run(['ctest','--test-dir','build','-N','--show-only=json-v1'],'registered')==0
registered=[v for v in json.loads((out/'registered.log').read_text())['tests'] if v.get('command') and Path(v['command'][0]).name==binary.name]
assert {v['name'].split('.',1)[1] for v in registered}==old|new
if label=='red-first':wanted={'RealArchiveHeadReopensOnlyAfterStoreBackedStartupValidation','AutomaticArchiverPublishesRealStoreWalAndPreservesExportBytes'}
elif label=='bad-duplicate':wanted={'QueuedWakeCannotConsumeTheSameDurableReceiptBeforeItsPreparedNotification'}
elif label=='bad-sparse':wanted={'SparseArchiveSlicesCannotResetSmallPrefixDeferralForever'}
elif label=='green-new':wanted=new
else:wanted=old|new
selected=[v for v in registered if v['name'].split('.',1)[1] in wanted];assert len(selected)==len(wanted)
meta['registered']=[v['name'] for v in selected];assert len(selected)==len(set(meta['registered']))
regex='^('+'|'.join(re.escape(v) for v in meta['registered'])+')$'
rc=run(['ctest','--test-dir','build','-R',regex,'--output-on-failure','--output-junit',str(out/'junit.xml'),'-j1'],'ctest')
x=ET.parse(out/'junit.xml').getroot();cases=x.findall('.//testcase');meta.update({'tests':len(cases),'failures':len(x.findall('.//failure')),'skips':len(x.findall('.//skipped')),'owned_after':{p:sha(root/p) for p in owned},'old_case_count':len(old),'new_case_count':len(new)})
audit.update({'objects_after':{i['object']:sha(i['object']) for i in entries},'dependencies_after':{p:sha(p) for p in deps},'archives_after':{p:sha(p) for p in audit['archives_before']},'external_after':{p:sha(p) for p in external},'binary_after':sha(binary)})
assert meta['owned_before']==meta['owned_after'];assert audit['dependencies_before']==audit['dependencies_after'];assert audit['archives_before']==audit['archives_after'];assert audit['external_before']==audit['external_after'];assert audit['binary_before']==audit['binary_after'];assert all(i['object_sha']==audit['objects_after'][i['object']] for i in entries);assert len(cases)==len(selected) and not meta['skips'];assert {v.get('name') for v in cases}==set(meta['registered'])
(out/'meta.json').write_text(json.dumps(meta,indent=2));(out/'scope-audit.json').write_text(json.dumps(audit,indent=2));print(json.dumps({'evidence':str(out),'tests':meta['tests'],'failures':meta['failures'],'rc':rc,'forced':False,'source_objects_libraries_stable':True}),flush=True)
if label=='red-first':assert rc==8 and meta['failures']==2
elif label=='bad-duplicate':
 failure=(out/'ctest.log').read_text()
 assert rc!=0 and meta['failures']==1
 assert ('runtime error:' in failure and 'ReplayArchiver.cpp' in failure) or 'SegFault' in failure
elif label=='bad-sparse':
 failure=(out/'ctest.log').read_text()
 assert rc==8 and meta['failures']==1
 assert 'Actual: false' in failure and 'Expected: true' in failure
else:assert rc==0 and meta['failures']==0
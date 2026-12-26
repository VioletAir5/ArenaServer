from pathlib import Path
import hashlib,json,shutil,subprocess,time

source=Path(__file__).resolve().parents[2]
mirror=source.parent/'day35-capacity-plan'
build=mirror/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
scratch=Path(__file__).parent
base='aaa43a105c50f80ee37a1998849819d0ce739229'
head='7b64b7371af024a6a87f21252007538a0404fa8b'
common='09ee94cb4bf2353153c6e16434a2a14ebc7f0d45'

def git(repo,*args):
    return subprocess.check_output(['git',*args],cwd=repo,text=True).strip()

def sha(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            digest.update(block)
    return digest.hexdigest()

tracked_expected={
    'services/gateway/app/main.cpp',
    'services/gateway/include/net/RemoteLobbyRoutes.h',
    'services/gateway/src/net/RemoteLobbyRoutes.cpp',
    'shared/CMakeLists.txt',
    'shared/include/rpc/Client.h',
    'shared/proto/rpc.proto',
    'shared/runtime/rpc.py',
    'shared/src/rpc/Client.cpp',
    'shared/src/rpc/Server.cpp',
    'tests/gateway/net/RemoteLobbyTest.cpp',
    'tests/shared/rpc/CMakeLists.txt',
    'tests/shared/rpc/RpcServerTest.cpp',
}
new_expected={
    'shared/include/tracing/TraceParent.h',
    'shared/runtime/trace_context.py',
    'tests/shared/rpc/TraceContextTest.py',
    'tests/shared/rpc/TraceParentTest.cpp',
}
assert git(source,'rev-parse','HEAD')==head and not git(source,'diff','--cached','--name-only')
assert git(mirror,'rev-parse','HEAD')==base and not git(mirror,'status','--porcelain')
assert 'ARENA_ENABLE_UBSAN:BOOL=ON' in (build/'CMakeCache.txt').read_text()
modified=set(git(source,'diff','--name-only').splitlines())
untracked=set(git(source,'ls-files','--others','--exclude-standard').splitlines())
assert modified==tracked_expected,(modified-tracked_expected,tracked_expected-modified)
assert untracked==new_expected,(untracked-new_expected,new_expected-untracked)
changes=[line.split(chr(9)) for line in git(source,'diff','--name-status','--no-renames',base).splitlines()]
assert all(len(change)==2 and change[0] in {'A','M'} for change in changes)
files=sorted({change[1] for change in changes}|untracked)
expected=set(git(source,'diff','--name-only',common,head).splitlines())|set(git(mirror,'diff','--name-only',common,base).splitlines())|modified|untracked
assert set(files)==expected
assert all((source/f).is_file() and not (source/f).is_symlink() and (source/f).resolve().is_relative_to(source) for f in files)
existing={f for f in files if git(mirror,'ls-files','--',f)}
result=scratch/('native-'+time.strftime('%Y%m%d-%H%M%S'))
result.mkdir()
e={'scope':'Normal Debug/UBSan build and trace-context wire tests on exact Day39 candidate',
   'mirror_base':base,'candidate_parent':head,
   'source_pins':{f:sha(source/f) for f in files},'commands':[]}

def run(name,argv):
    print('start',name,flush=True)
    log=result/(name+'.log')
    with log.open('wb') as out:
        rc=subprocess.run(argv,cwd=mirror,stdout=out,stderr=subprocess.STDOUT).returncode
    e['commands'].append({'name':name,'rc':rc,'sha256':sha(log)})
    print(name,rc,flush=True)
    print('\n'.join(log.read_text(errors='replace').splitlines()[-42:]),flush=True)
    if rc:
        raise RuntimeError(name)

changed=[]
try:
    for f in files:
        target=mirror/f
        assert target.resolve().is_relative_to(mirror) and not target.is_symlink()
        if f not in existing:
            assert not target.exists()
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes((source/f).read_bytes())
        changed.append(f)
    assert all(sha(mirror/f)==h for f,h in e['source_pins'].items())
    run('configure',['cmake','-S',str(mirror),'-B',str(build)])
    run('cmake',['cmake','--build',str(build),'--target','ArenaServer','ArenaLobby','ArenaAuth','ArenaRoom',
        'arena_rpc_trace_tests','arena_rpc_server_tests','arena_tests','-j','3'])
    run('cpp_codec',[str(build/'tests/shared/rpc/arena_rpc_trace_tests'),'--gtest_filter=TraceParentCodec.*','--gtest_output=xml:'+str(result/'codec.xml')])
    run('cpp_two_hop',[str(build/'tests/shared/rpc/arena_rpc_server_tests'),'--gtest_filter=RpcServerTest.W3cTraceParentFollowsTrustedContextAcrossReusedNativeChildCalls','--gtest_output=xml:'+str(result/'rpc.xml')])
    run('cpp_public_gateway',[str(build/'tests/arena_tests'),'--gtest_filter=TracedRemoteLobbyTest.CreatesDistinctParentsForSelectedPublicRoutes:RemoteLobbyTest.LoginStateRoomAndInputForwardOriginalPayloadWithOwnerProjection','--gtest_output=xml:'+str(result/'gateway.xml')])
    import xml.etree.ElementTree as xml
    for name,count in {'codec.xml':4,'rpc.xml':1,'gateway.xml':2}.items():
        document=xml.parse(result/name).getroot()
        assert int(document.attrib['tests'])==count and int(document.attrib['failures'])==0,(name,document.attrib)
    python=source.parents[2]/'.cache/storage-venv/bin/python'
    run('python_contract',[str(python),'-B',str(source/'tests/shared/rpc/TraceContextTest.py'),
      '--repository-root',str(source),'--descriptor',str(build/'shared/generated/rpc.desc'),
      '--report',str(result/'python-trace-context.json')])
    artifacts=['services/gateway/app/ArenaServer','services/lobby/ArenaLobby','services/auth/ArenaAuth',
               'services/room/worker/ArenaRoom','shared/generated/rpc.desc']
    view=result/'view'
    for a in artifacts:
        target=view/a
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(build/a,target)
    e['artifacts']={a:sha(view/a) for a in artifacts}
    assert all(sha(mirror/f)==h==sha(source/f) for f,h in e['source_pins'].items())
    e['status']='passed'
    e['view']=str(view)
except BaseException:
    e['status']='failed'
    raise
finally:
    restore=[f for f in changed if f in existing]
    if restore:
        subprocess.run(['git','restore','--worktree','--',*restore],cwd=mirror,check=True)
    for f in changed:
        if f not in existing:
            (mirror/f).unlink()
    assert not git(mirror,'status','--porcelain') and git(mirror,'rev-parse','HEAD')==base
    evidence=result/'evidence.json'
    evidence.write_text(json.dumps(e,indent=2)+'\n')
    print('evidence',evidence,sha(evidence),flush=True)
    if e['status']=='passed':
        (scratch/'native-active.json').write_text(json.dumps({'evidence':str(evidence),'sha256':sha(evidence)},indent=2)+'\n')

from pathlib import Path
import hashlib,json,shutil,subprocess,time
source=Path(__file__).resolve().parents[2]
mirror=source.parent/'day35-capacity-plan'
build=mirror/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
scratch=Path(__file__).parent
auth=['services/gateway/app/main.cpp','services/lobby/app/main.cpp','shared/CMakeLists.txt','tests/shared/logging/CMakeLists.txt']
new=['shared/include/logging/ProcessStructuredLog.h','shared/include/logging/UnixDatagramSink.h',
     'shared/src/logging/UnixDatagramSink.cpp','tests/shared/logging/UnixDatagramSinkTest.cpp']
files=[*auth,*new]
def git(repo,*args):
    return subprocess.check_output(['git',*args],cwd=repo,text=True).strip()
base=git(source,'rev-parse','HEAD')
assert git(mirror,'rev-parse','HEAD')==base and not git(mirror,'status','--porcelain')
assert set(git(source,'diff','--name-only').splitlines())==set(auth)
assert set(git(source,'ls-files','--others','--exclude-standard').splitlines())==set(new)
assert 'ARENA_ENABLE_UBSAN:BOOL=ON' in (build/'CMakeCache.txt').read_text()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
result=scratch/('standard-'+time.strftime('%Y%m%d-%H%M%S'))
result.mkdir()
view=result/'view'
e={'scope':'Repository CMake normal Debug/UBSan build with exact candidate source',
   'source_base':base,'source_pins':{f:sha(source/f) for f in files},'commands':[]}
def run(name,argv):
    log=result/(name+'.log')
    with log.open('wb') as out:
        rc=subprocess.run(argv,cwd=mirror,stdout=out,stderr=subprocess.STDOUT).returncode
    e['commands'].append({'name':name,'rc':rc,'sha256':sha(log)})
    print(name,rc,flush=True)
    print('\n'.join(log.read_text(errors='replace').splitlines()[-18:]),flush=True)
    if rc:
        raise RuntimeError(name)
changed=[]
try:
    for f in files:
        target=mirror/f
        assert target.is_relative_to(mirror) and not target.is_symlink()
        if f in new:
            assert not target.exists()
        target.write_bytes((source/f).read_bytes())
        changed.append(f)
    assert all(sha(mirror/f)==h for f,h in e['source_pins'].items())
    run('configure',['cmake','-S',str(mirror),'-B',str(build)])
    run('cmake',['cmake','--build',str(build),'--target','ArenaServer','ArenaLobby','ArenaAuth','ArenaRoom',
                 'arena_logging_sink_tests','arena_logging_tests','arena_rpc_trace_tests','-j','3'])
    run('ctest',['ctest','--test-dir',str(build),'--no-tests=error','--output-on-failure',
                 '-R','^StructuredLog(Cpp|Schema|UnixDatagram)$|^RpcTraceCpp$','-j','2'])
    artifacts=['services/gateway/app/ArenaServer','services/lobby/ArenaLobby','services/auth/ArenaAuth',
               'services/room/worker/ArenaRoom','shared/generated/rpc.desc']
    e['artifacts']={}
    for a in artifacts:
        target=view/a
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(build/a,target)
        e['artifacts'][a]=sha(target)
    assert all(sha(mirror/f)==h==sha(source/f) for f,h in e['source_pins'].items())
    e['status']='passed'
    e['view']=str(view)
except BaseException:
    e['status']='failed'
    raise
finally:
    restore=[f for f in changed if f in auth]
    if restore:
        subprocess.run(['git','restore','--worktree','--',*restore],cwd=mirror,check=True)
    for f in changed:
        if f in new:
            (mirror/f).unlink()
    assert not git(mirror,'status','--porcelain') and git(mirror,'rev-parse','HEAD')==base
    (result/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
    if e['status']=='passed':
        (scratch/'active.json').write_text(json.dumps({'evidence':str(result/'evidence.json')},indent=2)+'\n')

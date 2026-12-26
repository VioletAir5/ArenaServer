from pathlib import Path
import hashlib,json,shutil,subprocess,time
source=Path(__file__).resolve().parents[2]
mirror=source.parent/'day35-capacity-plan'
build=mirror/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
scratch=Path(__file__).parent
def git(repo,*args):
    return subprocess.check_output(['git',*args],cwd=repo,text=True).strip()
base='aaa43a105c50f80ee37a1998849819d0ce739229'
head='f9c3b2cf0874e16588e4c0cd16ee22a01f52d4c7'
assert git(source,'rev-parse','HEAD')==head
assert git(mirror,'rev-parse','HEAD')==base and not git(mirror,'status','--porcelain')
current=set(git(source,'diff','--name-only').splitlines())
untracked=set(git(source,'ls-files','--others','--exclude-standard').splitlines())
manifest=json.loads((scratch/'candidate-source-manifest.json').read_text())
assert current==set(manifest['modified']) and untracked==set(manifest['untracked'])
assert all(hashlib.sha256((source/f).read_bytes()).hexdigest()==h for f,h in manifest['source_pins'].items())
changes=[x.split(chr(9)) for x in git(source,'diff','--name-status','--no-renames',base).splitlines()]
assert all(len(x)==2 and x[0] in {'A','M'} for x in changes)
files=sorted({x[1] for x in changes}|untracked)
common='09ee94cb4bf2353153c6e16434a2a14ebc7f0d45'
expected=set(git(source,'diff','--name-only',common,head).splitlines())|set(git(mirror,'diff','--name-only',common,base).splitlines())|current
assert set(files)==expected|untracked
assert all((source/f).is_file() and not (source/f).is_symlink() and (source/f).resolve().is_relative_to(source) for f in files)
auth={f for f in files if git(mirror,'ls-files','--',f)}
new=set(files)-auth
assert 'ARENA_ENABLE_UBSAN:BOOL=ON' in (build/'CMakeCache.txt').read_text()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
result=scratch/('metrics-standard-'+time.strftime('%Y%m%d-%H%M%S'))
result.mkdir()
view=result/'view'
e={'scope':'Repository CMake normal Debug/UBSan build with exact candidate source',
   'source_base':base,'candidate_parent':head,'source_pins':{f:sha(source/f) for f in files},'commands':[]}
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
        assert target.resolve().is_relative_to(mirror) and not target.is_symlink()
        if f in new:
            assert not target.exists()
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes((source/f).read_bytes())
        changed.append(f)
    assert all(sha(mirror/f)==h for f,h in e['source_pins'].items())
    run('configure',['cmake','-S',str(mirror),'-B',str(build)])
    run('cmake',['cmake','--build',str(build),'--target','ArenaServer','ArenaLobby','ArenaAuth','ArenaRoom',
                 'arena_logging_sink_tests','arena_logging_tests','arena_rpc_trace_tests',
                 'arena_rpc_server_tests','arena_rpc_client_tests',
                 'arena_metrics_tests','arena_runtime_config_tests','arena_lobby_room_client_tests','arena_room_worker_tests','-j','3'])
    run('ctest',['ctest','--test-dir',str(build),'--no-tests=error','--output-on-failure',
                 '-R','^StructuredLog(Cpp|Schema|UnixDatagram)$|^ProcessStructuredLogPython$|^ServiceMetrics(Cpp|Python)$|^RuntimeControlTest\\.OptInMetricsScrapePreservesHealthAndDescriptorLifetime$|^RpcTraceCpp$|^RoomClientTest\\.(KnownContextCorrelatesRealWorkerCreateActivateAndExecute|DefaultIsUnaryAndCacheBoundsUseDerivedProfileCapacity)$|^RoomWorker\\.HealthReportsRealCacheAndStopReleasesDescriptors$','-j','2'])
    xml=build/'tests/shared/metrics/service-metrics.xml'
    cached_xml=result/'service-metrics.xml'
    shutil.copy2(xml,cached_xml)
    e['metrics_xml']={'path':str(cached_xml),'sha256':sha(cached_xml)}
    python=source.parents[2]/'.cache/storage-venv/bin/python'
    run('python_contract',[str(python),'-B',str(mirror/'tests/shared/runtime/MetricsTest.py'),
      '--repository-root',str(mirror),'--descriptor',str(build/'shared/generated/rpc.desc'),
      '--report',str(result/'python-metrics.json')])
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
        (scratch/'metrics-active.json').write_text(json.dumps({'evidence':str(result/'evidence.json')},indent=2)+'\n')

from pathlib import Path
import hashlib,json,os,subprocess,time,xml.etree.ElementTree as ET
source=Path(__file__).resolve().parents[2]
mirror=source.parent/'day35-capacity-plan'
build=mirror/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
files=['services/lobby/include/lobby/RoomMigration.h','services/lobby/src/RoomMigration.cpp',
       'services/lobby/src/LobbyAuthority.cpp','tests/lobby/RoomMigrationTest.cpp']
base='09ee94cb4bf2353153c6e16434a2a14ebc7f0d45'
def git(repo,*args):
    return subprocess.check_output(['git',*args],cwd=repo,text=True).strip()
assert git(mirror,'rev-parse','HEAD')==git(source,'rev-parse','HEAD')==base
assert not git(mirror,'status','--porcelain') and not git(source,'diff','--cached','--name-only')
assert set(git(source,'diff','--name-only').splitlines())==set(files)
assert not git(source,'ls-files','--others','--exclude-standard')
assert 'ARENA_ENABLE_UBSAN:BOOL=ON' in (build/'CMakeCache.txt').read_text()
subprocess.run(['git','diff','--check'],cwd=source,check=True)
subprocess.run(['clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--dry-run','--Werror',*files],cwd=source,check=True)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
output=Path(__file__).parent/('debug-ubsan-'+time.strftime('%Y%m%d-%H%M%S'))
output.mkdir()
report={'source_base':base,'source_pins':{f:sha(source/f) for f in files},'build':str(build),'commands':[],
        'status':'in_progress','total':0,'failed':0,'fault_injection':False,'formal_day35':False}
def run(name,argv,timeout=420):
    log=output/(name+'.log')
    with log.open('wb') as out:
        rc=subprocess.run(argv,cwd=mirror,stdout=out,stderr=subprocess.STDOUT,timeout=timeout,
                          env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'}).returncode
    report['commands'].append({'name':name,'argv':argv,'rc':rc,'sha256':sha(log)})
    print(name,rc,flush=True)
    print('\n'.join(log.read_text(errors='replace').splitlines()[-24:]),flush=True)
    if rc:
        raise RuntimeError(name)
def tests(name,binary,pattern,wanted):
    xml=output/(name+'.xml')
    run(name,[str(build/'tests/lobby'/binary),'--gtest_filter='+pattern,'--gtest_output=xml:'+str(xml)],120)
    result=ET.parse(xml).getroot()
    count=int(result.attrib['tests'])
    failures=int(result.attrib['failures'])+int(result.attrib.get('errors',0))
    assert count==wanted and failures==int(result.attrib.get('disabled',0))==0
    report['total']+=count
    report['failed']+=failures
    report[name]={'tests':count,'failed':failures,'xml':str(xml),'xml_sha256':sha(xml)}
affected=[]
try:
    for f in files:
        assert (source/f).is_file() and not (source/f).is_symlink()
        target=mirror/f
        assert target.is_file() and not target.is_symlink() and target.resolve().is_relative_to(mirror) and git(mirror,'ls-files','--',f)==f
        target.write_bytes((source/f).read_bytes())
        affected.append(f)
    assert all(sha(mirror/f)==h for f,h in report['source_pins'].items())
    run('cmake_config',['cmake','-S',str(mirror),'-B',str(build)])
    run('cmake_build',['cmake','--build',str(build),'--target','arena_room_migration_tests',
                      'arena_lobby_authority_tests','-j','3'])
    tests('migration_differential','arena_room_migration_tests','TickPlanReuseTest.*',6)
    tests('migration_existing','arena_room_migration_tests',
          'RoomMigrationTest.AcceptCostMatchesFullPlannerAndNeverChangesItsSeed:RoomMigrationTest.IntermediateWireLimitIsExactAndCannotBeRepairedByLaterPruning:RoomEncodingScratchTest.WireBoundariesMatchBatchedAndSequentialCanonicalDurability:CutoffBudget.ExactDualBoundsAreAtomicAndDuplicateOrWithdrawalPreservesOverlay',4)
    tests('authority_existing','arena_lobby_authority_tests',
          'LobbyAuthorityTest.DisjointApplyAndCutoffShareOneDurableWrite:LobbyAuthorityTest.DomainOnlyCommitRetainsThePublishedRoomProjection:QueueLocalMaintenanceTest.ClosedRoomApplyRetainsCoreWithLiveMatchTicket:QueueLocalMaintenanceTest.QueuedGenericPulseStillRunsExternalMutationOnce:LobbyAuthorityTest.RoomOnlyPruneDoesNotRewriteUnchangedDomain',5)
    assert all(sha(mirror/f)==h==sha(source/f) for f,h in report['source_pins'].items())
    report['status']='passed'
except BaseException:
    report['status']='failed'
    raise
finally:
    if affected:
        subprocess.run(['git','restore','--worktree','--',*affected],cwd=mirror,check=True)
    assert not git(mirror,'status','--porcelain') and git(mirror,'rev-parse','HEAD')==base
    result=output/'evidence.json'
    result.write_text(json.dumps(report,indent=2)+'\n')
    if report['status']=='passed':
        (Path(__file__).parent/'latest-verified.json').write_text(json.dumps({'evidence':str(result),'sha256':sha(result)},indent=2)+'\n')
    print('evidence',result,sha(result),report['status'],flush=True)

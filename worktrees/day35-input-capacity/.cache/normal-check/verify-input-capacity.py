
from pathlib import Path
import hashlib,json,subprocess,time,xml.etree.ElementTree as ET

source=Path(__file__).resolve().parents[2]
mirror=source.parent/'day35-capacity-plan'
build=mirror/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
scratch=Path(__file__).resolve().parent
base='aaa43a105c50f80ee37a1998849819d0ce739229'
def git(root,*args):
    return subprocess.check_output(['git',*args],cwd=root,text=True).strip()
def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            digest.update(block)
    return digest.hexdigest()
head=git(source,'rev-parse','HEAD')
assert head in ('93cd3bffee32f579a49082ea341495a8f037e84c',)
assert git(mirror,'rev-parse','HEAD')==base and not git(mirror,'status','--porcelain')
added={'shared/include/persistence/DurationStats.h'}
assert not git(source,'diff','--cached','--name-only')
assert not git(source,'ls-files','--others','--exclude-standard')
assert 'ARENA_ENABLE_UBSAN:BOOL=ON' in (build/'CMakeCache.txt').read_text()
expected={'services/lobby/include/lobby/LobbyAuthority.h','services/lobby/include/lobby/LobbyService.h',
          'services/lobby/src/LobbyAuthority.cpp','services/lobby/src/LobbyService.cpp',
          'services/lobby/src/RoomCoordinator.cpp','tests/lobby/LobbyAuthorityTest.cpp',
          'tests/lobby/LobbyServiceTest.cpp','tests/lobby/RoomCoordinatorTest.cpp'}
expected.update({'services/lobby/include/lobby/RoomClient.h','services/lobby/src/RoomCapacityPlan.h',
                 'services/lobby/src/RoomClient.cpp','shared/include/rpc/Client.h','shared/src/rpc/Client.cpp',
                 'tests/lobby/RoomCapacityPlanTest.cpp','tests/shared/rpc/RpcClientTest.cpp'})
expected.update(added|{'services/lobby/app/main.cpp','services/lobby/include/lobby/RoomCoordinator.h','shared/include/persistence/AtomicJournal.h',
                       'shared/src/persistence/AtomicJournal.cpp','tests/shared/persistence/AtomicJournalTest.cpp'})
expected.update({'tests/lobby/PublicFairnessController.py','tests/lobby/PublicFairnessControllerTest.py','tests/lobby/PublicProcessFixture.py'})
expected.update({
    'services/gateway/app/main.cpp','services/gateway/include/net/LobbyClient.h',
    'services/gateway/include/net/RejectionCounters.h','services/gateway/src/net/LobbyClient.cpp',
    'services/gateway/src/net/RejectionCounters.cpp','services/gateway/src/net/RequestDispatcher.cpp',
    'shared/include/rpc/Server.h','shared/src/rpc/Server.cpp',
    'tests/gateway/net/MessageDispatchTest.cpp','tests/gateway/net/RemoteLobbyTest.cpp',
    'tests/shared/rpc/RpcServerTest.cpp'
})
files=sorted(set(git(source,'diff','--name-only',base).splitlines())|added)
assert set(files)==expected, (files, expected)
subprocess.run(['git','diff','--check'],cwd=source,check=True)
dest=scratch/('debug-'+time.strftime('%Y%m%d-%H%M%S'))
dest.mkdir()
e={'status':'failed','scope':'Debug UBSan ordinary Day35 RoomInput admission attribution and durable publication reply wake',
    'mirror_base':base,'parent':head,'source_pins':{f:sha(source/f) for f in files},
    'commands':[],'tests':{}}
ev=dest/'evidence.json'
def run(name,argv):
    f=dest/(name+'.log')
    print('start',name,flush=True)
    with f.open('wb') as out:
        rc=subprocess.run(argv,cwd=mirror,stdout=out,stderr=subprocess.STDOUT).returncode
    e['commands'].append({'name':name,'rc':rc,'sha256':sha(f)})
    print(name,rc,flush=True)
    if rc:
        print('\n'.join(f.read_text(errors='replace').splitlines()[-50:]),flush=True)
        raise AssertionError(name)
def tests(label,binary,patterns,count):
    report=dest/(label+'.xml')
    run(label,[str(build/'tests'/binary),'--gtest_filter='+':'.join(patterns),'--gtest_output=xml:'+str(report)])
    x=ET.parse(report).getroot()
    assert int(x.attrib['tests'])==count and int(x.attrib['failures'])==0,(label,x.attrib)
    e['tests'][label]={'count':count,'xml_sha256':sha(report)}
touched=[]
try:
    for f in files:
        target=mirror/f
        assert not target.is_symlink() and target.resolve().is_relative_to(mirror)
        if f in added:
            assert not target.exists() and not git(mirror,'ls-files','--',f)
        else:
            assert target.is_file() and git(mirror,'ls-files','--',f)==f
        target.write_bytes((source/f).read_bytes())
        touched.append(f)
    assert all(sha(mirror/f)==h for f,h in e['source_pins'].items())
    run('configure',['cmake','-S',str(mirror),'-B',str(build)])
    run('build',['cmake','--build',str(build),'--target','ArenaLobby','ArenaServer',
      'arena_tests','arena_lobby_service_tests','arena_rpc_server_tests','-j','3'])
    gateway='arena_tests'
    rpc='shared/rpc/arena_rpc_server_tests'
    service='lobby/arena_lobby_service_tests'
    watch='LobbyServiceTest.RoomInputRepliesWakeOnDurablePublicationBeforeServicePoll'
    tests('gateway',gateway,[
      'MessageDispatchTest.PendingRequestsHaveAnExplicitBound',
      'RemoteLobbyClient.RoomInputCapacityCountsOnlyRefusedInput',
      'RemoteLobbyTest.LoginStateRoomAndInputForwardOriginalPayloadWithOwnerProjection',
      'MessageDispatchTest.NormalCompletionDiscardsLateCancelHandleAndCopies'],4)
    tests('rpc',rpc,[
      'RpcServerTest.ActiveCapacityCountsRefusedRequestAndAdmissionRecovers',
      'RpcServerTest.FragmentedWireAndNativeClientPreserveFrameworkMetadata',
      'RpcServerTest.ThousandSequentialOptInCallsUseOneSocketAndFreshContexts'],3)
    tests('service',service,[
      watch,
      'LobbyServiceTest.RoomInputServiceOverloadCountsOnlyTheJobLimit',
      'LobbyServiceTest.MatchStatusCompletesOnExactDurableCreateWithoutSecondMutation',
      'LobbyServiceTest.FirstRosterQueryWakesOnDurablePublicationBeforeServicePoll',
      'LobbyServiceTest.TwoPlayersReachDurableSettlementAndReplayJournalChecksumsStayValid'],5)
    for i in range(3):
        tests('publication-repeat-'+str(i+1),service,[watch],1)
    assert all(sha(mirror/f)==h==sha(source/f) for f,h in e['source_pins'].items())
    e['status']='passed'
finally:
    for f in added.intersection(touched):
        target=mirror/f
        assert not target.is_symlink() and target.is_file() and target.resolve().is_relative_to(mirror)
        target.unlink()
    modified=sorted(set(touched)-added)
    if modified:
        subprocess.run(['git','restore','--worktree','--',*modified],cwd=mirror,check=True)
    assert not git(mirror,'status','--porcelain')
    ev.write_text(json.dumps(e,indent=2)+'\n')
    print('evidence',ev,sha(ev),e['status'],flush=True)
    if e['status']=='passed':
        (scratch/'latest-debug.json').write_text(json.dumps({'evidence':str(ev),'sha256':sha(ev)},indent=2)+'\n')

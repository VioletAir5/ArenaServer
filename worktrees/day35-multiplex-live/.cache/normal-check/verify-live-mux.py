from pathlib import Path
import hashlib
import json
import re
import subprocess
import time
import xml.etree.ElementTree as ET

root=Path(__file__).resolve().parents[2]
out=Path(__file__).resolve().parent
build=root/'.cache/native-release'
parent='65995ee778db1bbb51ae25a3df292e403c434d25'
def git(*a):return subprocess.check_output(['git',*a],cwd=root,text=True).strip()
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert git('rev-parse','HEAD')==parent and not git('diff','--cached','--name-only')
files=sorted(set(git('diff','--name-only').splitlines()+git('ls-files','--others','--exclude-standard').splitlines()))
assert files and all(name.startswith(('services/','shared/','tests/','tools/runtime/')) for name in files)
subprocess.run(['git','diff','--check'],cwd=root,check=True)
scope={p for p in git('ls-files').splitlines() if Path(p).suffix in ('.h','.cpp','.proto','.cmake') or Path(p).name=='CMakeLists.txt'}
scope.update(files)
pins={name:sha(root/name) for name in sorted(scope)}
stamp=out/('verified-release-'+time.strftime('%Y%m%d-%H%M%S'));stamp.mkdir()
e={'status':'failed','scope':'Native Release normal production RoomInput targets and focused regressions',
   'parent':parent,'source_pins':{f:pins[f] for f in files},'commands':{},'cases':{}}
def run(label,argv,cwd=root):
    p=stamp/(label+'.log')
    print('start',label,flush=True)
    with p.open('wb') as log:
        rc=subprocess.run(argv,cwd=cwd,stdout=log,stderr=subprocess.STDOUT).returncode
    e['commands'][label]={'status':rc,'sha256':sha(p)}
    print(label,rc,flush=True)
    if rc:
        print('\n'.join(p.read_text(errors='replace').splitlines()[-90:]),flush=True)
        raise AssertionError(label)
    return p
def gtest(label,name,filters,count=None):
    path=build/'tests'/name
    x=stamp/(label+'.xml')
    run(label,[str(path),'--gtest_filter='+':'.join(filters),'--gtest_output=xml:'+str(x)])
    document=ET.parse(x).getroot()
    assert document.attrib['failures']=='0' and int(document.attrib['tests'])>0
    if count is not None:
        assert int(document.attrib['tests'])==count,(label,document.attrib)
    e['cases'][label]={'count':int(document.attrib['tests']),
      'cases':[row.attrib['classname']+'.'+row.attrib['name'] for row in document.iter('testcase')],
      'elf_sha256':sha(path),'xml_sha256':sha(x)}
try:
    assert 'ARENA_ENABLE_UBSAN:BOOL=OFF' in (build/'CMakeCache.txt').read_text()
    run('build',['cmake','--build',str(build),'--parallel','4','--target','ArenaServer','ArenaLobby',
         'ArenaRoom','ArenaAuth','arena_lobby_service_tests','arena_rpc_multiplex_tests',
         'arena_public_hot_producer','arena_tests'])
    gtest('mux','shared/rpc/arena_rpc_multiplex_tests',['MultiplexedChannel.*','MultiplexedRpc.*'],9)
    gtest('lobby','lobby/arena_lobby_service_tests',[
      'LobbyServiceTest.MultiplexedRoomInputsReplyFromDurableReceipts',
      'LobbyServiceTest.RoomInputRepliesWakeOnDurablePublicationBeforeServicePoll',
      'LobbyServiceTest.FirstRosterQueryWakesOnDurablePublicationBeforeServicePoll',
      'LobbyServiceTest.TwoPlayersReachDurableSettlementAndReplayJournalChecksumsStayValid'],4)
    gtest('gateway','arena_tests',['*InputMux*','*RoomInputMultiplex*',
       'RemoteLobbyClient.RoomInputCapacityCountsOnlyRefusedInput',
       'RemoteLobbyTest.LoginStateRoomAndInputForwardOriginalPayloadWithOwnerProjection',
       'MessageDispatchTest.PendingRequestsHaveAnExplicitBound'])
    names=e['cases']['gateway']['cases']
    assert any('Mux' in name or 'Multiplex' in name for name in names),names
    p=out/'launcher-fixture-unit.log'
    assert '[ERROR]' not in p.read_text() and 'Ran 9 tests' in p.read_text() and p.read_text().rstrip().endswith('OK')
    e['cases']['fixture']={'count':9,'log_sha256':sha(p)}
    assert all(sha(root/name)==h for name,h in pins.items())
    names=('services/auth/ArenaAuth','services/room/worker/ArenaRoom','services/lobby/ArenaLobby',
           'services/gateway/app/ArenaServer','tests/lobby/arena_public_hot_producer','shared/generated/rpc.desc')
    for name in names[:-1]:
        shared=subprocess.check_output(['readelf','-d',str(build/name)],text=True)
        assert all(x not in shared for x in ('libasan','libubsan'))
    e.update(status='passed')
    raw={'status':'built_pending_commit','view':str(build),'parent':parent,'source_pins':pins,
         'ELFs':{name:sha(build/name) for name in names},
         'compiler_commands_sha256':sha(build/'compile_commands.json')}
    p=out/'native-release-built.json';p.write_text(json.dumps(raw,indent=2)+'\n')
finally:
    p=stamp/'evidence.json';p.write_text(json.dumps(e,indent=2)+'\n')
    print('native release tests',p,sha(p),e['status'],flush=True)
    if e['status']=='passed':
        (out/'latest-debug.json').write_text(json.dumps({'evidence':str(p),'sha256':sha(p)},indent=2)+'\n')

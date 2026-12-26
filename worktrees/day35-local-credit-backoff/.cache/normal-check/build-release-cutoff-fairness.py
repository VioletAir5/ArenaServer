
from pathlib import Path
import hashlib, json, os, shlex, shutil, subprocess, time
import xml.etree.ElementTree as ET

os.umask(0o077)
source = Path(__file__).resolve().parents[2]
scratch = Path(__file__).resolve().parent
mirror = source.parent/'day35-capacity-plan'
base_worktree = source.parent/'day35-same-room-tick-batch'
baseline = 'aaa43a105c50f80ee37a1998849819d0ce739229'
runtime = 'services/lobby/src/RoomCoordinator.cpp'
regression = 'tests/lobby/RoomCoordinatorTest.cpp'
changed = {runtime, regression}
def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024), b''):
            digest.update(block)
    return digest.hexdigest()
def git(root, *args):
    return subprocess.check_output(['git',*args],cwd=root,text=True).strip()

assert git(mirror,'rev-parse','HEAD') == git(source,'rev-parse','HEAD') == baseline
assert not git(mirror,'status','--porcelain')
assert not git(source,'diff','--cached','--name-only')
assert not git(source,'ls-files','--others','--exclude-standard')
assert set(git(source,'diff','--name-only').splitlines()) == changed
subprocess.run(['git','diff','--check'],cwd=source,check=True)
reference = json.loads((base_worktree/'.cache/normal-check/latest-release.json').read_text())
assert sha(reference['evidence']) == reference['sha256'] == '8d15131874346c28e49243d11dbbb626f8d9ec97d708dcb6585e6c9ddcc63097'
archived = json.loads(Path(reference['evidence']).read_text())
assert archived['test_total']==225 and archived['test_failed']==0 and archived['mirror_head']==baseline
build = Path(archived['build_directory'])
assert sha(build/'compile_commands.json') == archived['compiler_commands_sha256']
assert all(sha(p)==digest for p,digest in archived['MD_closure'].items())
assert all(sha(build/p)==digest for p,digest in archived['ELFs'].items())
release = scratch/('release-'+time.strftime('%Y%m%d-%H%M%S'))
release.mkdir()
output = release/'view'
objects = release/'objects'
objects.mkdir()
data = {'status':'failed','scope':'Normal Release verification of Day35 byte-credit backoff in original dispatch order',
    'base':baseline,'base_release_evidence_sha256':reference['sha256'],
    'source_pins':{path:sha(source/path) for path in sorted(changed)},'commands':[],'tests':{},
    'link_inputs':{},'dependencies':{}}
evidence = release/'evidence.json'
def save():
    evidence.write_text(json.dumps(data,indent=2)+'\n')
def run(name, cmd, cwd, expected=0):
    log = release/(name+'.log')
    print('start', name, flush=True)
    env={k:v for k,v in os.environ.items() if not k.startswith('LD_')}
    started=time.monotonic()
    with log.open('wb') as stream:
        proc=subprocess.run(cmd,cwd=cwd,env=env,stdout=stream,stderr=subprocess.STDOUT,timeout=160)
    rc=proc.returncode
    data['commands'].append({'step':name,'rc':rc,'seconds':time.monotonic()-started,'sha256':sha(log)})
    save()
    print(name,rc,flush=True)
    if rc!=expected:
        print('\n'.join(log.read_text(errors='replace').splitlines()[-45:]),flush=True)
        raise AssertionError(name)
    return log

def compile_one(file):
    item=next(row for row in recipes if row['file']==str(mirror/file))
    args=shlex.split(item['command'])
    assert '-DNDEBUG' in args and '-O3' in args and not any('sanitize' in a for a in args)
    idx=args.index(item['file'])
    assert args[idx-1]=='-c'
    args[idx]=str(source/file)
    target=objects/(Path(file).stem+'.o')
    depfile=target.with_suffix('.d')
    args[args.index('-o')+1]=str(target)
    args+=['-MD','-MF',str(depfile),'-iquote',str((mirror/file).parent)]
    cwd=Path(item['directory'])
    run('compile-'+target.stem,args,cwd)
    lines=depfile.read_text().replace(chr(92)+'\n',' ').split(':',1)[1]
    for member in shlex.split(lines):
        p=(cwd/member).resolve()
        digest=sha(p)
        if p.is_relative_to(source):
            rel=str(p.relative_to(source))
            assert rel==file or archived['MD_closure'].get(str(mirror/rel))==digest,(p,digest)
        else:
            assert archived['MD_closure'].get(str(p))==digest,(p,digest)
        data['dependencies'][str(p)]=digest
    return target

def link(name, position, target, *, new_coordinator, new_test):
    folder=build/position
    args=shlex.split((folder/'CMakeFiles'/f'{target}.dir/link.txt').read_text())
    binary=output/position/name
    binary.parent.mkdir(parents=True,exist_ok=True)
    args[args.index('-o')+1]=str(binary)
    if new_test:
        pos=next(i for i,k in enumerate(args) if k.endswith('/RoomCoordinatorTest.cpp.o'))
        args[pos]=str(test_obj)
    if new_coordinator:
        args.insert(1,str(coordinator_obj))
    map_file=release/(name+'.map')
    args.append('-Wl,-Map='+str(map_file))
    for k,key in enumerate(args[1:],1):
        if args[k-1]!='-o' and not key.startswith('-') and (folder/key).is_file():
            p=(folder/key).resolve()
            data['link_inputs'][str(p)]=sha(p)
    run('link-'+name,args,folder)
    maps=map_file.read_text()
    if new_coordinator:
        assert str(coordinator_obj) in maps and '(RoomCoordinator.cpp.o)' not in maps
    else:
        assert '(RoomCoordinator.cpp.o)' in maps
    if new_test:
        assert str(test_obj) in maps and 'dir/RoomCoordinatorTest.cpp.o' not in maps
    return binary

def test(name, binary, names, expected=0):
    xml=release/(name+'.xml')
    log=run(name,[str(binary),'--gtest_filter='+':'.join(names),'--gtest_output=xml:'+str(xml)],
            source,expected)
    root=ET.parse(xml).getroot()
    count,fails=int(root.attrib['tests']),int(root.attrib['failures'])
    assert count==len(names) and fails==(1 if expected else 0),(count,fails)
    data['tests'][name]={'count':count,'failed':fails,'xml':str(xml),'xml_sha256':sha(xml)}
    return log

try:
    recipes=json.loads((build/'compile_commands.json').read_text())
    coordinator_obj=compile_one(runtime)
    test_obj=compile_one(regression)
    app=link('ArenaLobby','services/lobby','ArenaLobby',new_coordinator=True,new_test=False)
    baseline_test=link('coordinator-baseline','tests/lobby','arena_lobby_room_coordinator_tests',
                       new_coordinator=False,new_test=True)
    candidate_test=link('coordinator-candidate','tests/lobby','arena_lobby_room_coordinator_tests',
                        new_coordinator=True,new_test=True)
    new_case='RoomCoordinator.LocalDataPressureDoesNotDelayCanonicalCutoffs'
    test('baseline-regression',baseline_test,[new_case],1)
    tests=[new_case]+['RoomCoordinator.'+name for name in (
        'OrdinaryReplyRetainsTheQualifiedCutoffDomain',
        'ManualCreationRemainsPinnedUntilJoinThenRealCutoffPublishes',
        'ControlRevisionIgnoresTickReceiptAndCoreWritesButRetirementReconciles',
        'PublicationRunsTickBeforeTheFirstPollCanBeDue',
        'PendingTickDoesNotWaitForExpiredReceiptControl',
        'FirstRosterApplyGetsNextDataTurnBeforeOlderTick',
        'ReadyApplyGetsNextDataTurnBeforeOlderTick',
        'QueuedPruneUsesCurrentReceiptsAfterRealApplyAck',
    )]
    test('candidate-regressions',candidate_test,tests)
    for i in range(4):
        test('candidate-repeat-'+str(i+1),candidate_test,[new_case])
    log=run('dynamic-lobby',['/usr/bin/readelf','-d',str(app)],source)
    assert all(name not in log.read_text() for name in ('libubsan','libasan'))
    files=list(archived['ELFs'])+['shared/generated/rpc.desc']
    for path in files:
        if path=='services/lobby/ArenaLobby':
            continue
        target=output/path
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(build/path,target)
        assert sha(target)==sha(build/path)
    data['ELFs']={p:sha(output/p) for p in files}
    data['view']=str(output)
    data['objects']={str(p):sha(p) for p in (coordinator_obj,test_obj)}
    assert all(sha(p)==h for p,h in data['link_inputs'].items())
    assert all(sha(p)==h for p,h in archived['MD_closure'].items())
    assert all(sha(build/p)==h for p,h in archived['ELFs'].items())
    assert all(sha(source/p)==h for p,h in data['source_pins'].items())
    assert not git(mirror,'status','--porcelain')
    data['status']='passed'
finally:
    save()
    print('evidence',evidence,sha(evidence),flush=True)
    if data['status']=='passed':
        (scratch/'latest-release.json').write_text(json.dumps({'evidence':str(evidence),'sha256':sha(evidence)},indent=2)+'\n')

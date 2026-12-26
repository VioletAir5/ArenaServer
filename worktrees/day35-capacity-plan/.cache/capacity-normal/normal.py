#!/usr/bin/env python3
"""Fresh seven-suite capacity ordinary validation; prepare never imports products/tests."""
from pathlib import Path
import argparse,ast,datetime,hashlib,json,os,re,shlex,signal,subprocess,time,traceback
import xml.etree.ElementTree as ET
ROOT=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan');CACHE=Path(__file__).resolve().parent
BASE='134f9b54e97f26c577aa833ff92626c68781cb3c'
PYTHON='/home/wzt/ArenaServer/.cache/storage-venv/bin/python';GTEST=Path('/home/wzt/ArenaServer/build/_deps/googletest-src')
CPP={
 'model':('tests/lobby/RoomCapacityPlanTest.cpp','arena_capacity_plan_tests','tests/lobby',20),
 'authority':('tests/lobby/LobbyAuthorityTest.cpp','arena_lobby_authority_tests','tests/lobby',180),
 'service':('tests/lobby/LobbyServiceTest.cpp','arena_lobby_service_tests','tests/lobby',120),
 'room_client':('tests/lobby/RoomClientTest.cpp','arena_lobby_room_client_tests','tests/lobby',60),
 'coordinator':('tests/lobby/RoomCoordinatorTest.cpp','arena_lobby_room_coordinator_tests','tests/lobby',180),
 'migration':('tests/lobby/RoomMigrationTest.cpp','arena_room_migration_tests','tests/lobby',120),
 'worker':('tests/room/RoomWorkerTest.cpp','arena_room_worker_tests','tests/room',120)}
APPS={'ArenaLobby':'services/lobby/ArenaLobby','ArenaRoom':'services/room/worker/ArenaRoom'}
INVENTORY=ROOT/'.cache/capacity-tests/seven-suite-inventory.json'
def diff_sha():return hashlib.sha256(subprocess.check_output(['git','diff','--binary'],cwd=ROOT)).hexdigest()
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,v):p.write_text(json.dumps(v,indent=2)+'\n')
def git(*a):return subprocess.check_output(['git',*a],cwd=ROOT,text=True).strip()
def resource():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'threads':len(list(Path('/proc/self/task').iterdir()))}
def identity(pid):
    try:
        f=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()
        return {'pid':int(pid),'starttoken':int(f[19]),'pgid':int(f[2])}
    except (OSError,ValueError,IndexError):return None
def members(pgid):
    return [x for p in Path('/proc').iterdir() if p.name.isdecimal() for x in [identity(p.name)] if x and x['pgid']==pgid]
def inventories():
    frozen=json.loads(INVENTORY.read_text());result={}
    for label,(source,target,*_) in CPP.items():
        names=[a+'.'+b for a,b in re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)',(ROOT/source).read_text())]
        row=frozen['suites'][label];assert row['source']==source and row['cmake_target']==target and row['source_sha256']==sha(ROOT/source) and names==row['names'];result[label]=names
    assert [len(x) for x in result.values()]==[5,99,32,4,43,52,33]
    assert len(set(sum(result.values(),[])))==268
    return result

def inputs():
    manifests=[ROOT/'.cache/capacity-plan/c1-production-review.json',ROOT/'.cache/capacity-cutoff/source-review.json',INVENTORY,ROOT/'.cache/capacity-tests/final-manifest.json'];assert sha(manifests[-1])=='29c0de60314269a1746db2a0e44f6000f8ae14cb15b6552987fd5d8591f79246'
    frozen={**json.loads(manifests[0].read_text())['source_pins'],**json.loads(manifests[1].read_text())['sources']}
    frozen.update({x[0]:sha(ROOT/x[0]) for x in CPP.values()});assert all(sha(ROOT/p)==h for p,h in frozen.items())
    files={ROOT/p for p in frozen}|set(manifests)
    names=subprocess.check_output(['/usr/bin/rg','--files','--hidden','-g','CMakeLists.txt','-g','*.cmake','-g','!.cache/**','-g','!.git/**'],cwd=ROOT,text=True).splitlines();files.update(ROOT/x for x in names);files.add(ROOT/'CMakeLists.txt')
    for d in ['googletest/include','googletest/src','googletest/cmake']:files.update(p for p in (GTEST/d).rglob('*') if p.is_file())
    files.update([GTEST/'CMakeLists.txt',GTEST/'googletest/CMakeLists.txt',Path('/home/wzt/ArenaServer/.cache/storage-venv/pyvenv.cfg')])
    for tool in ['/usr/local/bin/cmake','/usr/bin/g++-15','/usr/bin/gcc-15','/usr/bin/gmake','/usr/bin/ar','/usr/bin/ranlib','/usr/bin/ld','/usr/bin/protoc','/usr/bin/rg',PYTHON]:files.update([Path(tool),Path(tool).resolve(strict=True)])
    return {str(p):sha(p) for p in sorted(files)},frozen

def prepare():
    assert git('rev-parse','HEAD')==BASE;inv=inventories();pins,frozen=inputs();stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')+'-'+str(os.getpid());out=CACHE/('normal-'+stamp);build=out/'build'
    cmds=[{'name':'configure','kind':'metadata','timeout_s':120,'argv':['/usr/local/bin/cmake','-S',str(ROOT),'-B',str(build),'-G','Unix Makefiles','-DCMAKE_BUILD_TYPE=Debug','-DCMAKE_CXX_FLAGS=','-DCMAKE_C_FLAGS=','-DCMAKE_EXE_LINKER_FLAGS=','-DCMAKE_CXX_COMPILER=/usr/bin/g++-15','-DCMAKE_C_COMPILER=/usr/bin/gcc-15','-DCMAKE_MAKE_PROGRAM=/usr/bin/gmake','-DARENA_ENABLE_UBSAN=ON','-DARENA_ENABLE_RPC_TESTS=OFF','-DARENA_RUNTIME_TEST_PYTHON='+PYTHON,'-DPython3_EXECUTABLE='+PYTHON,'-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST='+str(GTEST),'-DFETCHCONTENT_FULLY_DISCONNECTED=ON','-DBUILD_GMOCK=OFF']},{'name':'build_seven_suites_and_two_apps','kind':'metadata','timeout_s':900,'argv':['/usr/local/bin/cmake','--build',str(build),'--target',*[x[1] for x in CPP.values()],*APPS,'--parallel','2','--verbose']}]
    for label,(_,target,folder,timeout) in CPP.items():cmds.append({'name':'cpp_'+label,'kind':'cpp','suite':label,'timeout_s':timeout,'xml':str(out/(label+'.xml')),'argv':[str(build/folder/target),'--gtest_output=xml:'+str(out/(label+'.xml'))]})
    v={'status':'SOURCE_ONLY_PREPARED_NOT_RUN','base':BASE,'root':str(ROOT),'out':str(out),'build':str(build),'runner_sha256':sha(__file__),'source_freeze':frozen,'pins':pins,'inventories':inv,'commands':cmds,'actual_planned_unique':268,'old_objects_or_libraries_reused':0,'worktree_diff_sha256':diff_sha(),'worktree_status':git('status','--short'),'scope':'Fresh CMake Debug inheritedUBSanON seven suite targets + ArenaLobby/ArenaRoom COMPILE_ONLY. Current268 unique eachrun once. No product execution/PG/fault/benchmark/RPC fixture.','metadata_execution':'CMake try_compile and target post-build gtest_discover_tests --gtest_list_tests execute metadata only, never counted as case bodies.','closure':'Fresh unique build dir; public RPC/Co ABI callers compile from current134 sources; no old object/library reuse. Actual .o/.a/.d/flags/link/source/ELF hashes recorded after build. No whole-system header pin universe.'}
    path=CACHE/('plan-'+stamp+'.json');save(path,v);print(json.dumps({'plan':str(path),'sha256':sha(path),'runner_sha256':sha(__file__),'pins':len(pins),'source_frozen_files':len(frozen),'inventories':{k:len(x) for k,x in inv.items()},'commands':cmds},indent=2))
def execute(path):
    plan=json.loads(path.read_text());assert sha(__file__)==plan['runner_sha256'] and git('rev-parse','HEAD')==BASE and inventories()==plan['inventories'] and all(sha(p)==h for p,h in plan['pins'].items()) and diff_sha()==plan['worktree_diff_sha256'] and git('status','--short')==plan['worktree_status'];out=Path(plan['out']);out.mkdir();e={'status':'RUNNING','runner_identity':identity(os.getpid()),'plan_sha256':sha(path),'source_before':plan['source_freeze'],'resource_before':resource(),'commands':[],'actual_cases':{},'test_reports':{}}
    def run(command):
        row=dict(command);row.update(log=str(out/(row['name']+'.log')),signals=[]);e['commands'].append(row);save(out/'evidence.json',e)
        with Path(row['log']).open('w') as log:
            child=subprocess.Popen(row['argv'],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'});row['identity']=identity(child.pid);save(out/'evidence.json',e);print(json.dumps({'phase':row['name'],'identity':row['identity'],'out':str(out)}),flush=True)
            try:row['rc']=child.wait(timeout=row['timeout_s'])
            except subprocess.TimeoutExpired:
                row['timed_out']=True
                for sig in [signal.SIGTERM,signal.SIGKILL]:
                    current=identity(child.pid)
                    if current and current==row['identity'] and os.getpgid(child.pid)==child.pid:os.killpg(child.pid,sig);row['signals'].append(int(sig))
                    try:row['rc']=child.wait(timeout=5);break
                    except subprocess.TimeoutExpired:continue
        row['remaining_group']=members(child.pid);row['log_sha256']=sha(row['log']);save(out/'evidence.json',e);return row
    try:
        for command in plan['commands']:
            row=run(command)
            if command['kind']=='cpp':
                xml=Path(command['xml'])
                if xml.exists():
                    t=ET.parse(xml);cs=t.findall('.//testcase');e['actual_cases'][command['suite']]=[x.attrib['classname']+'.'+x.attrib['name'] for x in cs if x.attrib.get('status','run')=='run'];e['test_reports'][command['suite']]={'xml_sha256':sha(xml),'failures':len(t.findall('.//failure')),'errors':len(t.findall('.//error')),'skipped':len(t.findall('.//skipped'))}
                    assert not t.findall('.//failure') and not t.findall('.//error') and not t.findall('.//skipped')
            assert row.get('rc')==0 and not row.get('timed_out') and not row['remaining_group'],row['name']
            if command['kind']!='metadata':assert sorted(e['actual_cases'][command['suite']])==sorted(plan['inventories'][command['suite']])
        union=sum(e['actual_cases'].values(),[]);assert len(union)==len(set(union))==268;e['status']='CURRENT_CAPACITY268_ORDINARY_PASS'
    except BaseException:e['status']='FAILED_PRESERVED';e['traceback']=traceback.format_exc()
    finally:
        e['source_after']={p:sha(ROOT/p) for p in plan['source_freeze']};e['source_stable']=e['source_before']==e['source_after'];e['pins_stable']=all(sha(p)==h for p,h in plan['pins'].items());e['runner_stable']=sha(__file__)==plan['runner_sha256'];e['head_after']=git('rev-parse','HEAD');e['worktree_stable']=diff_sha()==plan['worktree_diff_sha256'] and git('status','--short')==plan['worktree_status'];e['resource_after']=resource();e['resource_stable']=e['resource_before']==e['resource_after'];e['live_owned_groups']=[n for row in e['commands'] if row.get('identity') for n in members(row['identity']['pgid'])];build=Path(plan['build']);e['artifacts']={}
        for pattern in ['**/*.o','**/*.a','**/*.d','**/link.txt','**/flags.make','CMakeCache.txt','compile_commands.json','shared/generated/rpc.desc']:
            for p in build.glob(pattern):
                if p.is_file():e['artifacts'][str(p)]=sha(p)
        for _,target,folder,_ in CPP.values():
            p=build/folder/target
            if p.is_file():e['artifacts'][str(p)]=sha(p)
        for relative in APPS.values():
            p=build/relative
            if p.is_file():e['artifacts'][str(p)]=sha(p)
        for command in plan['commands']:
            for key in ['xml','report']:
                p=Path(command[key]) if key in command else None
                if p and p.is_file():e['artifacts'][str(p)]=sha(p)
        db=build/'compile_commands.json'
        if db.exists():
            built_objects={str(Path(p).resolve()) for p in e['artifacts'] if p.endswith('.o')};e['actual_built_TUs']=[]
            for unit in json.loads(db.read_text()):
                argv=shlex.split(unit['command']);obj=Path(argv[argv.index('-o')+1]);obj=(obj if obj.is_absolute() else Path(unit['directory'])/obj).resolve()
                if str(obj) in built_objects:e['actual_built_TUs'].append(unit)
            e['flags_proven']=all('-g' in shlex.split(x['command']) and not any(f in x['command'] for f in ['fsanitize=address','fsanitize=thread']) for x in e['actual_built_TUs']) and all('-fsanitize=undefined' in shlex.split(x['command']) for x in e['actual_built_TUs'] if Path(x['file']).is_relative_to(ROOT))
            if not e['flags_proven']:e['status']='FAILED_PRESERVED'
        e['actual_unique_cases']=len(set(sum(e['actual_cases'].values(),[])))
        if not(e['source_stable'] and e['pins_stable'] and e['runner_stable'] and e['worktree_stable'] and e['head_after']==BASE and e['resource_stable'] and not e['live_owned_groups']):e['status']='FAILED_PRESERVED'
        save(out/'evidence.json',e);print(json.dumps({'status':e['status'],'out':str(out),'evidence_sha256':sha(out/'evidence.json'),'actual_unique':e['actual_unique_cases'],'source_stable':e['source_stable'],'resource_stable':e['resource_stable'],'all_groups_gone':not e['live_owned_groups']},indent=2),flush=True)
    raise SystemExit(0 if e['status']=='CURRENT_CAPACITY268_ORDINARY_PASS' else 1)
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--prepare',action='store_true');ap.add_argument('--execute',action='store_true');ap.add_argument('--plan',type=Path);a=ap.parse_args();assert a.prepare!=a.execute
    if a.prepare:prepare()
    else:assert a.plan;execute(a.plan.resolve())

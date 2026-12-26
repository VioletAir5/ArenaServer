#!/usr/bin/env python3
"""Incremental method-quota validation with retained184 and current88; prepare never imports products/tests."""
from pathlib import Path
import argparse,ast,datetime,hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback
import xml.etree.ElementTree as ET
ROOT=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan');CACHE=Path(__file__).resolve().parent
BASE='d0f3eb4c44dc4071e65f82cb61e3c9ebf03b5d8b'
PYTHON='/home/wzt/ArenaServer/.cache/storage-venv/bin/python';GTEST=Path('/home/wzt/ArenaServer/build/_deps/googletest-src')
BUILD=ROOT/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
CAP_E0=BUILD.parent/'evidence.json';E0=ROOT/'.cache/method-rpc-quota/normal-20261107-092200-973109-125893/evidence.json';CO=ROOT/'.cache/method-rpc-quota/j4-cancel-final-128335/evidence.json';AUDIT=ROOT/'.cache/method-rpc-quota/root-current271-audit.json'
INVENTORY=ROOT/'.cache/method-quota-tests/wake-stop-seal-seven-suite-inventory.json';QA=ROOT/'.cache/method-quota-tests/wake-stop-seal-final-manifest.json';PROD=CACHE/'source-review.json'
CPP={'model':('tests/lobby/RoomCapacityPlanTest.cpp','arena_capacity_plan_tests','tests/lobby',20),'coordinator':('tests/lobby/RoomCoordinatorTest.cpp','arena_lobby_room_coordinator_tests','tests/lobby',180),'service':('tests/lobby/LobbyServiceTest.cpp','arena_lobby_service_tests','tests/lobby',120),'room_client':('tests/lobby/RoomClientTest.cpp','arena_lobby_room_client_tests','tests/lobby',60)}
APPS={'ArenaLobby':'services/lobby/ArenaLobby'}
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
    for label,row in frozen['suites'].items():
        names=[a+'.'+b for a,b in re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)',(ROOT/row['path']).read_text())];assert names==row['names'] and sha(ROOT/row['path'])==row['sha256'];result[label]=names
    assert len(set(sum(result.values(),[])))==272 and sum(len(result[k]) for k in CPP)==88
    return result

def prepare():
    assert git('rev-parse','HEAD')==BASE;inv=inventories();prior=json.loads(E0.read_text());co=json.loads(CO.read_text());audit=json.loads(AUDIT.read_text());qa=json.loads(QA.read_text());prod=json.loads(PROD.read_text())
    frozen={**audit['source_pins'],**prod['source_pins'],qa['owned_source']['path']:qa['owned_source']['sha256']};assert all(sha(ROOT/p)==h for p,h in frozen.items())
    artifacts={p:h for p,h in json.loads(CAP_E0.read_text())['artifacts'].items() if Path(p).is_relative_to(BUILD)};artifacts.update({p:h for p,h in prior['artifacts'].items() if Path(p).is_relative_to(BUILD)});artifacts.update(co['new_co_artifacts']);assert all(sha(p)==h for p,h in artifacts.items())
    source_units=['services/lobby/src/RoomCoordinator.cpp','services/lobby/src/RoomClient.cpp','services/lobby/src/LobbyService.cpp','tests/lobby/RoomCapacityPlanTest.cpp','tests/lobby/RoomCoordinatorTest.cpp'];units=json.loads((BUILD/'compile_commands.json').read_text());objects={}
    for u in units:
        if str(Path(u['file']).resolve().relative_to(ROOT)) in source_units if Path(u['file']).is_relative_to(ROOT) else False:
            av=shlex.split(u['command']);op=Path(av[av.index('-o')+1]);objects[str((Path(u['directory'])/op).resolve())]=u
    assert len(objects)==5
    backups=set(objects)|{p+'.d' for p in objects}|{str(BUILD/'services/lobby'/('lib'+n+'.a')) for n in ['arena_lobby_room_coordinator','arena_lobby_room_client','arena_lobby_service']}|{str(BUILD/x[2]/x[1]) for x in CPP.values()}|{str(BUILD/x) for x in APPS.values()};assert len(backups)==18 and backups<=artifacts.keys()
    retained={}
    for label,xml in {'authority':CAP_E0.parent/'authority.xml','migration':ROOT/'.cache/capacity-normal/remaining85-119023/migration.xml','worker':ROOT/'.cache/capacity-normal/remaining85-119023/worker.xml'}.items():
        t=ET.parse(xml);names=[x.attrib['classname']+'.'+x.attrib['name'] for x in t.findall('.//testcase')];assert sorted(names)==sorted(inv[label]) and not t.findall('.//failure') and not t.findall('.//error') and not t.findall('.//skipped');retained[label]={'xml':str(xml),'sha256':sha(xml),'names':names}
    refs={AUDIT:sha(AUDIT),CAP_E0:sha(CAP_E0),E0:sha(E0),CO:sha(CO),QA:sha(QA),PROD:sha(PROD),INVENTORY:sha(INVENTORY)};refs.update({Path(p):h for p,h in audit['evidence'].items()});assert all(sha(p)==h for p,h in refs.items()) and sum(len(x['names']) for x in retained.values())==184
    stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')+'-'+str(os.getpid());out=CACHE/('normal-'+stamp)
    commands=[{'name':'incremental_build','kind':'metadata','timeout_s':600,'argv':['/usr/local/bin/cmake','--build',str(BUILD),'--target',*[x[1] for x in CPP.values()],'ArenaLobby','--parallel','2','--verbose']}]
    for k,(_,target,folder,timeout) in CPP.items():commands.append({'name':'cpp_'+k,'kind':'cpp','suite':k,'timeout_s':timeout,'xml':str(out/(k+'.xml')),'argv':[str(BUILD/folder/target),'--gtest_output=xml:'+str(out/(k+'.xml'))]})
    pins={str(ROOT/p):h for p,h in frozen.items()};pins.update({str(p):h for p,h in refs.items()});pins.update({str(p):sha(p) for p in [Path('/home/wzt/ArenaServer/.clang-format'),Path('/usr/local/bin/cmake'),Path('/usr/bin/g++-15'),Path('/usr/bin/ar'),Path('/usr/bin/ranlib'),BUILD/'CMakeCache.txt',BUILD/'compile_commands.json']})
    v={'status':'SOURCE_ONLY_PREPARED_NOT_RUN','base':BASE,'root':str(ROOT),'out':str(out),'build':str(BUILD),'runner_sha256':sha(__file__),'source_freeze':frozen,'pins':pins,'inventories':inv,'retained':retained,'commands':commands,'artifacts_before':artifacts,'backups':{p:artifacts[p] for p in sorted(backups)},'expected_compile_units':objects,'worktree_diff_sha256':diff_sha(),'worktree_status':git('status','--short'),'scope':'Same currentd0f3 Debug CMake/inheritedUBSan; no configure or old12ab reuse. Expected five actualMake TUs,3AR/5links measured. Run current88 once; retain qualified184 => current271 unique. ArenaLobby compileonly. No business/PG/fault/benchmark.'}
    path=CACHE/('plan-'+stamp+'.json');save(path,v);print(json.dumps({'plan':str(path),'plan_sha256':sha(path),'runner_sha256':sha(__file__),'pins':len(pins),'backup_files':len(backups),'retained':184,'planned_current':88,'matrix_unique':272,'commands':commands},indent=2))
def execute(path):
    plan=json.loads(path.read_text());assert sha(__file__)==plan['runner_sha256'] and git('rev-parse','HEAD')==BASE and inventories()==plan['inventories'] and all(sha(p)==h for p,h in plan['pins'].items()) and diff_sha()==plan['worktree_diff_sha256'] and git('status','--short')==plan['worktree_status'];assert all(sha(p)==h for p,h in plan['artifacts_before'].items());out=Path(plan['out']);out.mkdir();backup=out/'prebuild';backup.mkdir();
    for p,h in plan['backups'].items():
        dst=backup/Path(p).relative_to(BUILD);dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dst);assert sha(dst)==h
    e={'status':'RUNNING','runner_identity':identity(os.getpid()),'plan_sha256':sha(path),'source_before':plan['source_freeze'],'resource_before':resource(),'commands':[],'actual_cases':{},'test_reports':{}}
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
        union=sum(e['actual_cases'].values(),[]);assert len(union)==len(set(union))==88;e['status']='SHUTDOWN_SEAL88_CURRENT_PLUS184_RETAINED_PASS'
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
        e['other_artifacts_unchanged']=all(sha(p)==h for p,h in plan['artifacts_before'].items() if p not in plan['backups']);e['retained_stable']=all(sha(x['xml'])==x['sha256'] for x in plan['retained'].values());e['retained_cases']=plan['retained'];e['backup_hashes']={p:sha(backup/Path(p).relative_to(BUILD)) for p in plan['backups']};e['actual_recompiled_objects']=[p for p in plan['expected_compile_units'] if Path(p).stat().st_mtime_ns!=(backup/Path(p).relative_to(BUILD)).stat().st_mtime_ns];
        if not(e['other_artifacts_unchanged'] and e['retained_stable'] and e['backup_hashes']==plan['backups']):e['status']='FAILED_PRESERVED'
        e['actual_unique_cases']=len(set(sum(e['actual_cases'].values(),[])))
        if not(e['source_stable'] and e['pins_stable'] and e['runner_stable'] and e['worktree_stable'] and e['head_after']==BASE and e['resource_stable'] and not e['live_owned_groups']):e['status']='FAILED_PRESERVED'
        save(out/'evidence.json',e);print(json.dumps({'status':e['status'],'out':str(out),'evidence_sha256':sha(out/'evidence.json'),'actual_unique':e['actual_unique_cases'],'source_stable':e['source_stable'],'resource_stable':e['resource_stable'],'all_groups_gone':not e['live_owned_groups'],'retained_cases':184,'matrix_unique':e['actual_unique_cases']+184},indent=2),flush=True)
    raise SystemExit(0 if e['status']=='SHUTDOWN_SEAL88_CURRENT_PLUS184_RETAINED_PASS' else 1)
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--prepare',action='store_true');ap.add_argument('--execute',action='store_true');ap.add_argument('--plan',type=Path);a=ap.parse_args();assert a.prepare!=a.execute
    if a.prepare:prepare()
    else:assert a.plan;execute(a.plan.resolve())

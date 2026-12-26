#!/usr/bin/env python3
"""Incremental frozen-scope validation; prepare requires explicit final source binding and never runs products/tests."""
from pathlib import Path
import argparse,ast,datetime,hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback
import xml.etree.ElementTree as ET
ROOT=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan');CACHE=Path(__file__).resolve().parent
BINDING=CACHE/'source-binding.json'
SPEC=json.loads(BINDING.read_text())
BASE=SPEC['base_commit']
PYTHON='/home/wzt/ArenaServer/.cache/storage-venv/bin/python';GTEST=Path('/home/wzt/ArenaServer/build/_deps/googletest-src')
BUILD=ROOT/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
SOURCE=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-data-preflight')
PRIOR=SOURCE/'.cache/inherited-metadata-normal-v3/normal-20261107-193146-181984/evidence.json'
PRIOR_QA=SOURCE/'.cache/inherited-metadata-normal-v3/normal-20261107-193146-181984/root-qa286-audit.json'
PRIOR_PLAN=SOURCE/'.cache/inherited-metadata-normal-v3/plan.json'
PRIOR_PLAN_SHA='aa38d4d52dc778cebf30a6fab3d3d7a5708adeed2ff2fa49fda522a35371cdbd'
QA=Path(SPEC['qa_manifest']) if SPEC['qa_manifest'] else None
PROD=Path(SPEC['production_review']) if SPEC['production_review'] else None
CHANGED=SPEC['changed_paths'] or []
ALL_CPP={'model':('tests/lobby/RoomCapacityPlanTest.cpp','arena_capacity_plan_tests','tests/lobby',20),'authority':('tests/lobby/LobbyAuthorityTest.cpp','arena_lobby_authority_tests','tests/lobby',180),'coordinator':('tests/lobby/RoomCoordinatorTest.cpp','arena_lobby_room_coordinator_tests','tests/lobby',180),'service':('tests/lobby/LobbyServiceTest.cpp','arena_lobby_service_tests','tests/lobby',120),'room_client':('tests/lobby/RoomClientTest.cpp','arena_lobby_room_client_tests','tests/lobby',60),'migration':('tests/lobby/RoomMigrationTest.cpp','arena_room_migration_tests','tests/lobby',180),'worker':('tests/room/RoomWorkerTest.cpp','arena_room_worker_tests','tests/room',120),'journal':('tests/shared/persistence/AtomicJournalTest.cpp','arena_atomic_journal_tests','tests/shared/persistence',180)}
CPP={k:ALL_CPP[k] for k in (SPEC['current_suites'] or [])}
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
    rows=json.loads(QA.read_text())['test_files'];result={}
    paths={row[0]:label for label,row in ALL_CPP.items()}
    assert len(rows)==len(ALL_CPP)
    for row in rows:
        label=paths[row['path']]
        names=[a+'.'+b for a,b in re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)',(SOURCE/row['path']).read_text())]
        assert names==row['tests'] and sha(SOURCE/row['path'])==row['sha256'];result[label]=names
    assert len(set(sum(result.values(),[])))==sum(len(v) for v in result.values())
    assert set(result)==set(ALL_CPP) and all(result[k] for k in CPP)
    return result
def archive_paths():
    result=[]
    for target in SPEC['archive_targets']:
        matches=list(BUILD.rglob('CMakeFiles/'+target+'.dir/link.txt'));assert len(matches)==1
        recipe=matches[0];argv=shlex.split(recipe.read_text().splitlines()[0])
        assert Path(argv[0]).name in ('ar','gcc-ar','llvm-ar') and '-o' not in argv
        result.append(str((recipe.parent.parent.parent/argv[2]).resolve()))
    return result
def tracked(root):
    names=subprocess.check_output(['git','ls-files','-z'],cwd=root).decode().split('\0');return {p:sha(root/p) for p in names if p}
def dep_paths(unit,obj):
    raw=Path(str(obj)+'.d').read_text().replace('\\\n',' ');return sorted({str((Path(unit['directory'])/p).resolve()) for p in shlex.split(raw.partition(':')[2])})
def prepare():
    assert SPEC['status']=='FROZEN_SOURCE_SCOPE_ROOT_REVIEWED' and QA and PROD and SPEC['independent_production_review'] and CHANGED and CPP and SPEC['expected_compile_sources'] and SPEC['archive_targets'],'UNBOUND: final Atomic/AH source, inventory and existing/newborn dependency scope must be explicitly reviewed first'
    assert git('rev-parse','HEAD')==BASE and not git('status','--porcelain','--untracked-files=no')
    assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=SOURCE,text=True).strip()==BASE
    inv=inventories();prior=json.loads(PRIOR.read_text());assert sha(PRIOR_PLAN)==PRIOR_PLAN_SHA;prior_plan=json.loads(PRIOR_PLAN.read_text());old_journal=json.loads((CACHE/'baseline-journal-inventory.json').read_text())['names']
    assert SPEC['focused_case'] and SPEC['focused_case'] in inv['journal'] and SPEC['focused_case'] not in old_journal
    assert set(CPP)==set(ALL_CPP),'All eight suites must run now; no retained-case substitution'
    assert sum(len(v) for v in prior['actual_cases'].values())==286
    assert all(set(prior['actual_cases'][k]).issubset(inv[k]) for k in prior['actual_cases']),'Original286 names must be retained'
    assert len(old_journal)==31 and set(old_journal).issubset(inv['journal']),'Original31 Journal names must be retained'
    assert all(sha(SOURCE/p)==h for p,h in SPEC['candidate_source_pins'].items()),'Final source freeze differs'
    a=tracked(ROOT);b=tracked(SOURCE);assert a.keys()==b.keys();different=[p for p in a if a[p]!=b[p]];assert sorted(different)==sorted(CHANGED)
    frozen={**prior['source_pins'],**{p:b[p] for p in CHANGED}};assert all(sha(SOURCE/p)==h for p,h in frozen.items())
    artifacts={**prior_plan['artifacts_before'],**prior['current_mutable_artifact_pins']};artifacts={p:h for p,h in artifacts.items() if Path(p).is_relative_to(BUILD)};assert all(sha(p)==h for p,h in artifacts.items())
    source_units=SPEC['expected_compile_sources'];objects={};affected={};newborn_units={}
    for u in json.loads((BUILD/'compile_commands.json').read_text()):
        av=shlex.split(u['command']);op=Path(av[av.index('-o')+1]);obj=(Path(u['directory'])/op).resolve()
        selected=u['file'] in [str(ROOT/p) for p in source_units]
        if selected:objects[str(obj)]=u
        has_object=obj.exists();has_dep=Path(str(obj)+'.d').exists()
        if not has_object or not has_dep:
            if selected:
                assert not has_object and not has_dep and u['file'] in [str(ROOT/p) for p in CHANGED]
                newborn_units[str(obj)]={'unit':u,'source':u['file'],'reason':'Configured compile_commands unit has no prior object or dependency file'}
            continue
        deps=dep_paths(u,obj);hits=[p for p in CHANGED if str(ROOT/p) in deps]
        if hits:affected[str(obj)]={'unit':u,'hits':hits,'raw_d_sha256':sha(str(obj)+'.d'),'resolved_dependencies':deps}
    assert len(objects)==len(source_units) and set(objects)==set(affected)|set(newborn_units)
    products=set(objects)|{p+'.d' for p in objects}|set(archive_paths())|{str(BUILD/x[2]/x[1]) for x in CPP.values()}|{str(BUILD/x) for x in APPS.values()}
    backups={p for p in products if Path(p).is_file()};absent_before=sorted(products-backups)
    assert set(absent_before)==set(SPEC['expected_newborn_outputs']),'Absent artifacts must be explicitly reviewed, never fake-backed up'
    assert all(Path(p).is_file() for p in backups)
    newly_pinned_preexisting_artifacts=[p for p in sorted(backups) if p not in artifacts]
    for p in newly_pinned_preexisting_artifacts:artifacts[p]=sha(p)
    retained={}
    assert not retained and set(inv)==set(CPP),'This production qualification reruns all original suites'
    current_count=sum(len(inv[k]) for k in CPP);retained_count=sum(len(x['names']) for x in retained.values());matrix_count=current_count+retained_count
    for label,row in retained.items():
        assert sha(row['xml'])==row['sha256'];t=ET.parse(row['xml']);assert not t.findall('.//failure') and not t.findall('.//error') and not t.findall('.//skipped') and sorted(row['names'])==sorted(inv[label])
    refs=[PRIOR,PRIOR_PLAN,PRIOR_QA,QA,PROD,Path(SPEC['independent_production_review']),BINDING]+[Path(p) for p in SPEC['additional_reviews']];pins={str(p):sha(p) for p in refs};pins.update({str(SOURCE/p):h for p,h in frozen.items()});pins.update({str(p):sha(p) for p in [Path('/home/wzt/ArenaServer/.clang-format'),Path('/usr/local/bin/cmake'),Path('/usr/bin/g++-15'),Path('/usr/bin/ar'),Path('/usr/bin/ranlib'),CACHE/'baseline-journal-inventory.json',BUILD/'CMakeCache.txt',BUILD/'compile_commands.json']})
    stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')+'-'+str(os.getpid());out=CACHE/('normal-'+stamp)
    commands=[{'name':'incremental_build','kind':'metadata','timeout_s':600,'argv':['/usr/local/bin/cmake','--build',str(BUILD),'--target',*[x[1] for x in CPP.values()],'ArenaLobby','--parallel','2','--verbose']}]
    _,focused_target,focused_folder,focused_timeout=ALL_CPP['journal']
    commands.append({'name':'cpp_journal_focused','kind':'cpp','suite':'journal','focused':True,'timeout_s':focused_timeout,'xml':str(out/'journal-focused.xml'),'argv':[str(BUILD/focused_folder/focused_target),'--gtest_filter='+SPEC['focused_case'],'--gtest_output=xml:'+str(out/'journal-focused.xml')]})
    for k,(_,target,folder,timeout) in CPP.items():commands.append({'name':'cpp_'+k,'kind':'cpp','suite':k,'timeout_s':timeout,'xml':str(out/(k+'.xml')),'argv':[str(BUILD/folder/target),'--gtest_output=xml:'+str(out/(k+'.xml'))]})
    v={'status':'PREPARED_AWAITING_ROOT_MIRROR_AND_NATIVE_GRANT','base':BASE,'root':str(ROOT),'source_root':str(SOURCE),'out':str(out),'build':str(BUILD),'runner_sha256':sha(__file__),'source_freeze':frozen,'pins':pins,'inventories':inv,'retained':retained,'commands':commands,'artifacts_before':artifacts,'backups':{p:artifacts[p] for p in sorted(backups)},'newly_pinned_preexisting_artifacts':newly_pinned_preexisting_artifacts,'current_count':current_count,'retained_count':retained_count,'matrix_count':matrix_count,'source_binding_sha256':sha(BINDING),'expected_compile_units':objects,'actual_dependency_proof':affected,'newborn_compile_units':newborn_units,'absent_before':absent_before,'focused_case':SPEC['focused_case'],'mirror_expected_tracked':b,'mirror_before_tracked':a,'changed_paths':CHANGED,'worktree_diff_sha256':hashlib.sha256(subprocess.check_output(['git','diff','--binary'],cwd=SOURCE)).hexdigest(),'worktree_status':subprocess.check_output(['git','status','--short'],cwd=SOURCE,text=True).strip(),'scope':'Root mirrors only final bound frozen paths before execute; runner NEVER mirrors. Same Debug/inheritedUBSan CMake; no configure/newSan. Actual.d intersection selects compile units. Current/byte-identical qualified retained suites listed separately. Full Co executable includes RoomJobIndex.*. All eight suites execute anew: original286+Journal31 names and final additions preserved; zero retained cases. Focused new Journal case executes once separately and is not double-counted unique. Existing outputs backed up; newborn outputs explicitly absent. ArenaLobby Debug linkonly if needed; no Release or performance products touched.'}
    path=CACHE/('plan-'+stamp+'.json');save(path,v);print(json.dumps({'plan':str(path),'plan_sha256':sha(path),'runner_sha256':sha(__file__),'backup_files':len(backups),'actual_dependency_TUs':len(affected),'planned_current':current_count,'retained':retained_count,'matrix_unique':matrix_count,'requires_Root_mirror':CHANGED},indent=2))

def execute(path):
    plan=json.loads(path.read_text());assert sha(__file__)==plan['runner_sha256'] and git('rev-parse','HEAD')==BASE and tracked(ROOT)==tracked(SOURCE)==plan['mirror_expected_tracked'] and inventories()==plan['inventories'] and all(sha(p)==h for p,h in plan['pins'].items()) and diff_sha()==plan['worktree_diff_sha256'] and git('status','--short')==plan['worktree_status'];assert all(sha(p)==h for p,h in plan['artifacts_before'].items());assert all(not Path(p).exists() for p in plan['absent_before']);out=Path(plan['out']);out.mkdir();backup=out/'prebuild';backup.mkdir();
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
                    t=ET.parse(xml);cs=t.findall('.//testcase');names=[x.attrib['classname']+'.'+x.attrib['name'] for x in cs if x.attrib.get('status','run')=='run']
                    report={'xml_sha256':sha(xml),'failures':len(t.findall('.//failure')),'errors':len(t.findall('.//error')),'skipped':len(t.findall('.//skipped'))}
                    if command.get('focused'):
                        e['focused_actual_cases']=names;e['focused_test_report']=report
                        assert names==[plan['focused_case']]
                    else:e['actual_cases'][command['suite']]=names;e['test_reports'][command['suite']]=report
                    assert not t.findall('.//failure') and not t.findall('.//error') and not t.findall('.//skipped')
            assert row.get('rc')==0 and not row.get('timed_out') and not row['remaining_group'],row['name']
            if command['name']=='incremental_build':
                compiled=[line.split('Building CXX object',1)[1].strip() for line in Path(row['log']).read_text().splitlines() if 'Building CXX object' in line]
                paths=[str((BUILD/p).resolve()) for p in compiled]
                assert len(paths)==len(set(paths))==len(plan['expected_compile_units']) and set(paths)==set(plan['expected_compile_units']),('Unexpected compile scope',compiled)
                e['actual_current_compile_objects']=paths
                e['actual_current_compile_executions']=len(paths)
                e['fresh_dependency_proof']={}
                for obj,unit in plan['expected_compile_units'].items():
                    if obj in plan['newborn_compile_units']:assert Path(obj).is_file() and Path(obj+'.d').is_file()
                    else:assert Path(obj).stat().st_mtime_ns!=(backup/Path(obj).relative_to(BUILD)).stat().st_mtime_ns
                    deps=dep_paths(unit,obj)
                    assert unit['file'] in deps
                    for changed in plan['actual_dependency_proof'].get(obj,{}).get('hits',[]):assert str(ROOT/changed) in deps
                    e['fresh_dependency_proof'][obj]={'raw_d_sha256':sha(obj+'.d'),'resolved_dependencies':deps}
            if command['kind']!='metadata' and not command.get('focused'):assert sorted(e['actual_cases'][command['suite']])==sorted(plan['inventories'][command['suite']])
        union=sum(e['actual_cases'].values(),[]);assert len(union)==len(set(union))==plan['current_count'];e['status']='ALL_CURRENT_EIGHT_SUITES_PASS_WITH_SEPARATE_FOCUSED_JOURNAL_PASS'
    except BaseException:e['status']='FAILED_PRESERVED';e['traceback']=traceback.format_exc()
    finally:
        e['source_after']={p:sha(ROOT/p) for p in plan['source_freeze']};e['source_stable']=e['source_before']==e['source_after'];e['pins_stable']=all(sha(p)==h for p,h in plan['pins'].items());e['runner_stable']=sha(__file__)==plan['runner_sha256'];e['head_after']=git('rev-parse','HEAD');e['mirror_sources_stable']=tracked(ROOT)==tracked(SOURCE)==plan['mirror_expected_tracked'];e['worktree_stable']=diff_sha()==plan['worktree_diff_sha256'] and git('status','--short')==plan['worktree_status'];e['resource_after']=resource();e['resource_stable']=e['resource_before']==e['resource_after'];e['live_owned_groups']=[n for row in e['commands'] if row.get('identity') for n in members(row['identity']['pgid'])];build=Path(plan['build']);e['artifacts']={}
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
        e['other_artifacts_unchanged']=all(sha(p)==h for p,h in plan['artifacts_before'].items() if p not in plan['backups']);e['retained_stable']=all(sha(x['xml'])==x['sha256'] for x in plan['retained'].values());e['retained_cases']=plan['retained'];e['backup_hashes']={p:sha(backup/Path(p).relative_to(BUILD)) for p in plan['backups']};e['actual_recompiled_objects']=[p for p in plan['expected_compile_units'] if p in plan['newborn_compile_units'] or Path(p).stat().st_mtime_ns!=(backup/Path(p).relative_to(BUILD)).stat().st_mtime_ns];
        if not(e['other_artifacts_unchanged'] and e['retained_stable'] and e['backup_hashes']==plan['backups']):e['status']='FAILED_PRESERVED'
        e['actual_unique_cases']=len(set(sum(e['actual_cases'].values(),[])));e['actual_focused_case_executions']=len(e.get('focused_actual_cases',[]));e['actual_test_case_executions']=sum(len(x) for x in e['actual_cases'].values())+e['actual_focused_case_executions']
        if not(e['mirror_sources_stable'] and e['source_stable'] and e['pins_stable'] and e['runner_stable'] and e['worktree_stable'] and e['head_after']==BASE and e['resource_stable'] and not e['live_owned_groups']):e['status']='FAILED_PRESERVED'
        save(out/'evidence.json',e);print(json.dumps({'status':e['status'],'out':str(out),'evidence_sha256':sha(out/'evidence.json'),'actual_unique':e['actual_unique_cases'],'focused_executions':e['actual_focused_case_executions'],'all_case_executions':e['actual_test_case_executions'],'actual_current_compile_executions':e.get('actual_current_compile_executions'),'source_stable':e['source_stable'],'resource_stable':e['resource_stable'],'all_groups_gone':not e['live_owned_groups'],'retained_cases':plan['retained_count'],'matrix_unique':e['actual_unique_cases']+plan['retained_count']},indent=2),flush=True)
    raise SystemExit(0 if e['status']=='ALL_CURRENT_EIGHT_SUITES_PASS_WITH_SEPARATE_FOCUSED_JOURNAL_PASS' else 1)
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--prepare',action='store_true');ap.add_argument('--execute',action='store_true');ap.add_argument('--plan',type=Path);a=ap.parse_args();assert a.prepare!=a.execute
    if a.prepare:prepare()
    else:assert a.plan;execute(a.plan.resolve())

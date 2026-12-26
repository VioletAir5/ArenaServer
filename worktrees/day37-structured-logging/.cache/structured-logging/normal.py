#!/usr/bin/env python3
"""Closed ordinary foundation build/tests; prepare is source-only, execute requires Root grant."""
from pathlib import Path
import argparse,ast,datetime,hashlib,json,os,re,shlex,signal,subprocess,time
import xml.etree.ElementTree as ET
ROOT=Path('/home/wzt/ArenaServer/.cache/worktrees/day37-structured-logging')
CACHE=Path(__file__).resolve().parent
BASE='12ab146dc640efdaff6aac0bee1eb01e2ec8c42e'
GTEST=Path('/home/wzt/ArenaServer/build/_deps/googletest-src')
CMAKE='/usr/local/bin/cmake'
PYTHON='/usr/bin/python3'
OWNED=['shared/include/logging/StructuredLog.h','shared/src/logging/StructuredLog.cpp','shared/runtime/structured_log.py','tests/shared/logging/StructuredLogTest.cpp','tests/shared/logging/StructuredLogSchemaTest.py','tests/shared/logging/CMakeLists.txt','shared/CMakeLists.txt','tests/CMakeLists.txt','shared/proto/rpc.proto']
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
    cpp=(ROOT/OWNED[3]).read_text()
    ci=[a+'.'+b for a,b in re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)',cpp)]
    tree=ast.parse((ROOT/OWNED[4]).read_text())
    pi=[c.name+'.'+f.name for c in tree.body if isinstance(c,ast.ClassDef) for f in c.body if isinstance(f,(ast.FunctionDef,ast.AsyncFunctionDef)) and f.name.startswith('test_')]
    assert len(ci)==len(set(ci)) and len(pi)==len(set(pi))
    expected_xml=int(re.search(r'if len\(cases\) != (\d+)',(ROOT/OWNED[4]).read_text()).group(1))
    assert len(ci)==expected_xml
    return {'cpp':ci,'python':pi,'unique_union':len(ci)+len(pi),'skip_expected':0}
def inputs():
    files={ROOT/p for p in OWNED}
    files.add(ROOT/'CMakeLists.txt')
    cmake_files=subprocess.check_output(['/usr/bin/rg','--files','--hidden','-g','CMakeLists.txt','-g','*.cmake','-g','!.cache/**','-g','!.git/**'],cwd=ROOT,text=True).splitlines()
    files.update(ROOT/name for name in cmake_files)
    for sub in ['googletest/include','googletest/src','googletest/cmake']:
        files.update(p for p in (GTEST/sub).rglob('*') if p.is_file())
    files.update([GTEST/'CMakeLists.txt',GTEST/'googletest/CMakeLists.txt'])
    for x in [CMAKE,PYTHON,'/usr/bin/g++-15','/usr/bin/gcc-15','/usr/bin/gmake','/usr/bin/ar','/usr/bin/ranlib','/usr/bin/ld','/usr/bin/as','/usr/bin/readelf','/usr/bin/ldd','/usr/bin/rg','/usr/libexec/gcc/x86_64-linux-gnu/15/cc1plus','/usr/lib/x86_64-linux-gnu/libcrypto.so.3','/usr/include/openssl/evp.h','/usr/include/openssl/opensslv.h']:
        files.add(Path(x).resolve(strict=True))
        files.add(Path(x))
    return {str(p):sha(p) for p in sorted(files)}
def prepare():
    assert git('rev-parse','HEAD')==BASE
    shared=(ROOT/'shared/CMakeLists.txt').read_text()
    assert 'target_link_libraries(arena_logging PUBLIC OpenSSL::Crypto Threads::Threads)' in shared
    stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')+'-'+str(os.getpid())
    out=CACHE/('normal-'+stamp);build=out/'build';xml=out/'structured-log.xml';report=out/'structured-log-report.json'
    commands=[{'name':'configure','timeout_s':120,'argv':[CMAKE,'-S',str(ROOT),'-B',str(build),'-G','Unix Makefiles','-DCMAKE_BUILD_TYPE=Debug','-DCMAKE_CXX_FLAGS=','-DCMAKE_C_FLAGS=','-DCMAKE_EXE_LINKER_FLAGS=','-DCMAKE_CXX_COMPILER=/usr/bin/g++-15','-DCMAKE_C_COMPILER=/usr/bin/gcc-15','-DCMAKE_MAKE_PROGRAM=/usr/bin/gmake','-DARENA_ENABLE_UBSAN=ON','-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST='+str(GTEST),'-DFETCHCONTENT_FULLY_DISCONNECTED=ON','-DBUILD_GMOCK=OFF']},{'name':'build_target_only','timeout_s':300,'argv':[CMAKE,'--build',str(build),'--target','arena_logging_tests','--parallel','2','--verbose']},{'name':'elf_dynamic_metadata','timeout_s':10,'argv':['/usr/bin/readelf','-d',str(build/'tests/shared/logging/arena_logging_tests')]},{'name':'actual_shared_libraries','timeout_s':10,'argv':['/usr/bin/ldd',str(build/'tests/shared/logging/arena_logging_tests')]},{'name':'cpp_once','timeout_s':20,'argv':[str(build/'tests/shared/logging/arena_logging_tests'),'--gtest_output=xml:'+str(xml)]},{'name':'python_once','timeout_s':20,'argv':[PYTHON,'-B',str(ROOT/OWNED[4]),'--repository-root',str(ROOT),'--xml',str(xml),'--report',str(report)]}]
    v={'status':'PREPARED_NOT_RUN','base_commit':BASE,'root':str(ROOT),'runner_sha256':sha(__file__),'pins':inputs(),'source_sha256':{p:sha(ROOT/p) for p in OWNED},'tracked_diff_sha256':hashlib.sha256(subprocess.check_output(['git','diff','HEAD','--'],cwd=ROOT)).hexdigest(),'inventory':inventories(),'out':str(out),'build':str(build),'cpp_xml':str(xml),'python_report':str(report),'commands':commands,'scope':'Ordinary Debug inherited UBSan ON, target-only; no new sanitizer. C++ ONCE then Python ONCE consumes same XML; direct commands match the two CMake tests without CTest fixture re-execution. No services/DB/fault/benchmark/network.','dependency_scope':'Fresh logging production/test TUs plus actual GTest/gTestMain target dependencies. No arena_shared/protobuf/product chain. GTest source reused offline; no prior object or ELF reuse. Actual compile DB/objects/link files collected after build; no future ELF hashes.','timeout_cleanup':'Before each TERM/KILL require same stored live leader birth token and os.getpgid(pid)==pid. Fast-gone leaders are not signalled. Every command has a fresh dedicated process group.'}
    p=CACHE/('plan-'+stamp+'.json');save(p,v);print(json.dumps({'plan':str(p),'sha256':sha(p),'runner_sha256':sha(__file__),'inventory':v['inventory'],'pin_count':len(v['pins']),'commands':commands},indent=2))
def execute(plan_path):
    plan=json.loads(plan_path.read_text());assert plan['runner_sha256']==sha(__file__) and git('rev-parse','HEAD')==plan['base_commit']==BASE
    assert inventories()==plan['inventory']
    assert all(sha(p)==h for p,h in plan['pins'].items()),'Frozen input changed before launch'
    assert hashlib.sha256(subprocess.check_output(['git','diff','HEAD','--'],cwd=ROOT)).hexdigest()==plan['tracked_diff_sha256']
    out=Path(plan['out']);out.mkdir();e={'status':'RUNNING','plan':str(plan_path),'plan_sha256':sha(plan_path),'runner_identity':identity(os.getpid()),'resource_before':resource(),'commands':[],'cpp_actual':[],'python_actual':[],'retained_cases':0,'scope':plan['scope']};save(out/'evidence.json',e)
    child=None
    def run(command):
        nonlocal child
        row=dict(command);row['log']=str(out/(row['name']+'.log'));row['monotonic_begin']=time.monotonic();row['signals']=[];e['commands'].append(row)
        with Path(row['log']).open('w') as log:
            child=subprocess.Popen(row['argv'],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
            row['identity']=identity(child.pid);save(out/'evidence.json',e);print(json.dumps({'phase':row['name'],'identity':row['identity'],'out':str(out)}),flush=True)
            try:row['exit_code']=child.wait(timeout=row['timeout_s'])
            except subprocess.TimeoutExpired:
                row['timed_out']=True
                for sig,wait in [(signal.SIGTERM,5),(signal.SIGKILL,5)]:
                    current=identity(child.pid)
                    if current==row['identity'] and current and os.getpgid(child.pid)==child.pid:
                        os.killpg(child.pid,sig);row['signals'].append(int(sig))
                    try:row['exit_code']=child.wait(timeout=wait);break
                    except subprocess.TimeoutExpired:continue
                if child.poll() is None:raise RuntimeError('Owned command did not close after bounded cleanup')
        row['monotonic_end']=time.monotonic();row['group_members_after']=members(child.pid);row['log_sha256']=sha(row['log']);save(out/'evidence.json',e)
        assert row['exit_code']==0 and not row.get('timed_out') and not row['group_members_after'],row['name']+' failed; dependent stages stopped'
    try:
        for command in plan['commands']:
            run(command)
            if command['name']=='cpp_once':
                tree=ET.parse(plan['cpp_xml']);cases=tree.findall('.//testcase');e['cpp_actual']=[x.attrib['classname']+'.'+x.attrib['name'] for x in cases]
                assert sorted(e['cpp_actual'])==sorted(plan['inventory']['cpp']) and not tree.findall('.//failure') and not tree.findall('.//error') and not tree.findall('.//skipped')
            if command['name']=='python_once':
                report=json.loads(Path(plan['python_report']).read_text());log=Path(e['commands'][-1]['log']).read_text()
                e['python_actual']=[cl+'.'+method for method,cl in re.findall(r'^(test_\w+) \((?:__main__\.)?(\w+)(?:\.test_\w+)?\) \.\.\. ',log,re.M)]
                assert sorted(e['python_actual'])==sorted(plan['inventory']['python'])
                assert report['status']=='PASS' and report['python_tests_run']==len(e['python_actual']) and report['cpp_unique_cases']==len(e['cpp_actual']) and report['failures']==report['errors']==report['skipped']==0
                assert report['cpp_xml_sha256']==sha(plan['cpp_xml']) and report['python_module_sha256']==sha(ROOT/'shared/runtime/structured_log.py')
                e['python_report']=report
        e['status']='ORDINARY_FOUNDATION_CASES_PASS'
    except BaseException as error:
        e['status']='FAILED_PRESERVED';e['error']=str(error)
    finally:
        xml=Path(plan['cpp_xml'])
        if xml.is_file():
            try:
                xt=ET.parse(xml);xc=xt.findall('.//testcase');e['cpp_actual']=[x.attrib['classname']+'.'+x.attrib['name'] for x in xc if x.attrib.get('status','run')=='run']
                e['cpp_result_counts']={'run':len(e['cpp_actual']),'failures':len(xt.findall('.//failure')),'errors':len(xt.findall('.//error')),'skipped':len(xt.findall('.//skipped'))}
            except Exception as error:e['cpp_xml_parse_error']=str(error)
        pylog=out/'python_once.log'
        if pylog.exists():e['python_actual']=[cl+'.'+method for method,cl in re.findall(r'^(test_\w+) \((?:__main__\.)?(\w+)(?:\.test_\w+)?\) \.\.\. ',pylog.read_text(),re.M)]
        e['runner_stable']=sha(__file__)==plan['runner_sha256']
        e['source_after']={p:sha(ROOT/p) for p in OWNED};e['source_stable']=e['source_after']==plan['source_sha256'];e['head_after']=git('rev-parse','HEAD');e['frozen_pins_after_stable']=all(sha(p)==h for p,h in plan['pins'].items());e['resource_after']=resource()
        e['owned_group_members_after']=[x for row in e['commands'] if row.get('identity') for x in members(row['identity']['pgid'])];e['all_owned_groups_gone']=not e['owned_group_members_after'];e['resource_stable']=e['resource_before']==e['resource_after']
        build=Path(plan['build']);artifacts={}
        for pattern in ['**/*.o','**/*.a','**/link.txt','**/flags.make','**/*.d','CMakeCache.txt','compile_commands.json','tests/shared/logging/arena_logging_tests']:
            for p in build.glob(pattern):
                if p.is_file():artifacts[str(p)]=sha(p)
        for key in ['cpp_xml','python_report']:
            p=Path(plan[key])
            if p.is_file():artifacts[str(p)]=sha(p)
        e['build_and_result_artifacts']=artifacts
        db=build/'compile_commands.json'
        if db.exists():
            e['actual_target_compile_entries']=[x for x in json.loads(db.read_text()) if any(n in x['file'] for n in ['StructuredLog.cpp','StructuredLogTest.cpp','gtest-all.cc','gtest_main.cc'])]
        if e.get('actual_target_compile_entries'):
            entries=e['actual_target_compile_entries'];e['actual_target_TU_inventory']=[x['file'] for x in entries]
            e['ordinary_flags_proven']=len(entries)==4 and all('-g' in shlex.split(x['command']) and not any(flag in x['command'] for flag in ['fsanitize=address','fsanitize=thread']) for x in entries) and all('-fsanitize=undefined' in x['command'] for x in entries if 'StructuredLog' in x['file'])
            if not e['ordinary_flags_proven']:e['status']='FAILED_PRESERVED'
        ll=out/'actual_shared_libraries.log'
        if ll.exists():
            libs={p for p in re.findall(r'(?:=>\s+)?(/[^\s()]+)',ll.read_text()) if Path(p).is_file()}
            e['actual_DSO_sha256']={p:sha(p) for p in sorted(libs)}
            e['no_new_sanitizers']=not any(any(x in p for x in ['libasan','libtsan']) for p in libs)
            if not e['no_new_sanitizers']:e['status']='FAILED_PRESERVED'
        e['actual_current_unique_cases']=len(set('cpp:'+x for x in e['cpp_actual'])|set('python:'+x for x in e['python_actual']))
        if not(e['runner_stable'] and e['source_stable'] and e['frozen_pins_after_stable'] and e['head_after']==BASE and e['all_owned_groups_gone'] and e['resource_stable']):e['status']='FAILED_PRESERVED'
        if e['status']=='ORDINARY_FOUNDATION_CASES_PASS' and e['actual_current_unique_cases']!=plan['inventory']['unique_union']:e['status']='FAILED_PRESERVED'
        save(out/'evidence.json',e);print(json.dumps({'status':e['status'],'out':str(out),'evidence_sha256':sha(out/'evidence.json'),'current_unique_cases':e['actual_current_unique_cases'],'groups_gone':e['all_owned_groups_gone'],'source_stable':e['source_stable'],'resource_stable':e['resource_stable']},indent=2),flush=True)
    raise SystemExit(0 if e['status']=='ORDINARY_FOUNDATION_CASES_PASS' else 1)
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--prepare',action='store_true');ap.add_argument('--execute',action='store_true');ap.add_argument('--plan',type=Path);args=ap.parse_args();assert args.prepare != args.execute
    if args.prepare:prepare()
    else:assert args.plan;execute(args.plan.resolve())

#!/usr/bin/env python3
"""Build current production libraries and independent J64 helper; never run business."""
import argparse, hashlib, json, os, pathlib, re, shlex, shutil, signal, subprocess
HERE=pathlib.Path(__file__).resolve().parent
PLAN=HERE/'plan.json'
P=json.loads(PLAN.read_text())
T=json.loads((HERE/'release-baseline.json').read_text())
C=json.loads((HERE/'build-commands.json').read_text())
def sha(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def git(*args): return subprocess.check_output(['git',*args],cwd=P['root'],text=True).strip()
def inputs():
    for path,h in P['pins'].items(): assert sha(path)==h,('input drift',path)
def source():
    assert P['source_commit'] and git('rev-parse','HEAD')==P['source_commit']
    assert not git('status','--porcelain','--untracked-files=no')
    inputs()
    assert P['normal_audit'] and sha(P['normal_audit']['path'])==P['normal_audit']['sha256']
def stable_originals(after=False):
    for path,item in {**T['objects'],**T['extra_objects']}.items():
        if after and path in T['mutable_objects']: continue
        assert sha(path)==item['sha256'] and pathlib.Path(path).stat().st_mtime_ns==item['mtime_ns'],('original object drift',path)
    for path,h in {**T['archives'],**T['extra_archives']}.items():
        if after and path in T['archive_recipes']: continue
        assert sha(path)==h,('original archive drift',path)
    for group in (T['protected'],T['flags'],T['DSOs']):
        for path,h in group.items(): assert sha(path)==h,('protected input drift',path)
    for key in ('base_V18','base_V19','base_V20','base_V21','base_V22','base_V23'):
        assert sha(T[key+'_evidence'])==T[key+'_evidence_sha256']
    if not after:
        assert all(not pathlib.Path(path).exists() for path in T['absent_before'])
def depfiles(path):
    text=pathlib.Path(path).read_text().replace(chr(92)+chr(10),' ')
    result={}
    for token in shlex.split(text.split(':',1)[1]):
        p=pathlib.Path(token)
        if not p.is_absolute(): p=pathlib.Path(T['build'])/p
        p=p.resolve(); assert p.is_file(),('missing dependency',p)
        result[str(p)]=sha(p)
    return result
def ar_members(path):
    data=pathlib.Path(path).read_bytes()
    assert data.startswith(b'!<arch>\n'),'Expected ordinary GNU archive'
    pos=8; names=b''; result={}
    while pos<len(data):
        header=data[pos:pos+60]; assert len(header)==60 and header[58:60]==bytes((96,10))
        count=int(header[48:58]); name=header[:16].decode().strip()
        payload=data[pos+60:pos+60+count]; assert len(payload)==count
        pos+=60+count+(count%2)
        if name=='//': names=payload; continue
        if name in ('/','/SYM64/'): continue
        if name.startswith('#1/'):
            length=int(name[3:]); name=payload[:length].decode().rstrip('\0'); payload=payload[length:]
        elif name.startswith('/') and name[1:].isdigit():
            offset=int(name[1:]); end=names.find(b'/\n',offset); assert end>=0
            name=names[offset:end].decode()
        else: name=name.rstrip('/')
        assert name not in result,('duplicate archive member',name)
        result[name]=hashlib.sha256(payload).hexdigest()
    assert pos==len(data)
    return result

def identity(pid):
    f=(pathlib.Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()
    return {'pid':pid,'starttoken':int(f[19])}

def same(old):
    try: return identity(old['pid'])==old
    except (FileNotFoundError,ProcessLookupError): return False

def group(pid):
    result=[]
    for p in pathlib.Path('/proc').iterdir():
        if not p.name.isdigit():continue
        try:
            if int((p/'stat').read_text().rsplit(')',1)[1].split()[2])==pid:result.append(int(p.name))
        except (FileNotFoundError,ProcessLookupError,PermissionError):pass
    return result

ap=argparse.ArgumentParser()
ap.add_argument('--bind-source')
ap.add_argument('--normal-audit')
ap.add_argument('--normal-audit-sha')
ap.add_argument('--out')
ap.add_argument('--run',action='store_true')
a=ap.parse_args()
if a.bind_source:
    assert P['source_commit'] is None and P['normal_audit'] is None and not a.run and not a.out
    assert a.normal_audit and a.normal_audit_sha and sha(a.normal_audit)==a.normal_audit_sha
    inputs(); stable_originals()
    assert git('rev-parse','HEAD')==a.bind_source and not git('status','--porcelain','--untracked-files=no')
    for f,h in P['candidate_source_pins'].items():
        assert h and sha(pathlib.Path(P['root'])/f)==h,('candidate source differs',f)
    files=[f for f in git('ls-files').splitlines() if f=='CMakeLists.txt' or f.endswith('/CMakeLists.txt') or
           (f.startswith(('shared/','domain/','services/auth/','services/match/','services/room/','services/lobby/')) and pathlib.Path(f).suffix in ('.h','.hpp','.cpp','.proto'))]
    P['pins'].update({str(pathlib.Path(P['root'])/f):sha(pathlib.Path(P['root'])/f) for f in files})
    P['source_commit']=a.bind_source
    P['normal_audit']={'path':str(pathlib.Path(a.normal_audit).resolve()),'sha256':a.normal_audit_sha}
    P['pins'][P['normal_audit']['path']]=a.normal_audit_sha
    P['state']='TESTED_SOURCE_BOUND_NOT_BUILT_NOT_RUN'
    PLAN.write_text(json.dumps(P,indent=2)+'\n')
    print(json.dumps({'status':P['state'],'plan_sha':sha(PLAN)}))
    raise SystemExit(0)
assert a.run and a.out and not a.normal_audit and not a.normal_audit_sha,'Separate Root build grant required'
source(); stable_originals()
out=pathlib.Path(a.out).resolve(); assert out.is_relative_to(HERE) and not out.exists()
out.mkdir(); (out/'before').mkdir()
fd_before=len(list(pathlib.Path('/proc/self/fd').iterdir()))
threads_before=len(list(pathlib.Path('/proc/self/task').iterdir()))
e={'status':'RELEASE_LIBRARY_AND_INDEPENDENT_HELPER_BUILD_STARTED','source_commit':P['source_commit'],
   'plan_sha':sha(PLAN),'normal_audit':P['normal_audit'],'profile':P['profile'],'prepared_files':P['prepared_files'],
   'commands':[],'backups':{},'absent_before':T['absent_before'],'business_run':False,'formal_slo':False,'forced':False,
   # Legacy supervisor field means complete linked origin closure, NOT new compile count.
   'fresh_TU_count':None,'planned_complete_linked_TUs':53,'planned_current_production_TU_count':2,
   'planned_current_new_helper_TU_count':1,'planned_current_linked_TU_count':3,'planned_unlinked_new_service_TU_count':0,
   'retained_compatible_TU_count':50,'all_repo_objects_from_fresh_build':False,
   'legacy_origin_fields_semantics':{
       'fresh_TU_count':'53 is the complete traceable linked origin closure (50 retained + 2 current linked production + 1 current helper), NOT 53 current fresh compiles',
       'all_repo_objects_from_fresh_build':'True means every linked object has verified original-fresh or current-build provenance, NOT that all were rebuilt in this invocation',
       'current_freshness':'Only actual_current_compile_executions=3 (2 production AH/Atomic + 1 helper) counts this invocation; retained_compatible_TU_count=50; Service is retained and unlinked'},
   'fd_before':fd_before,'threads_before':threads_before}
def save(): (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def expand(values): return [v.replace('<OUT>',str(out)) for v in values]

def run(label, argv, cwd, seconds=120):
    row = {'label': label, 'argv': argv, 'cwd': cwd}
    e['commands'].append(row)
    with (out / (label + '.log')).open('wb') as log:
        child = subprocess.Popen(argv, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            owned = identity(child.pid)
        except FileNotFoundError:
            # A very short ar/readelf command may already have exited.
            owned = {'pid': child.pid, 'starttoken': None}
        row['identity'] = owned
        save()
        try:
            rc = child.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            e['forced'] = True
            row['timeout'] = True
            row['cleanup_signals'] = []
            try:
                if same(owned) and os.getpgid(child.pid) == child.pid:
                    os.killpg(child.pid, signal.SIGTERM)
                    row['sent_signal'] = 'SIGTERM'
                    row['cleanup_signals'].append({'signal': 'SIGTERM', 'identity': owned})
            except ProcessLookupError:
                pass
            try:
                rc = child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                # Only this owned compiler/linker group: never a business process.
                try:
                    if same(owned) and os.getpgid(child.pid) == child.pid:
                        os.killpg(child.pid, signal.SIGKILL)
                        row['cleanup_signals'].append({'signal': 'SIGKILL', 'identity': owned})
                except ProcessLookupError:
                    pass
                try:
                    rc = child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    rc = None
                    row['cleanup_residual_requires_root_handling'] = True
        row.update(rc=rc, pid_gone=not same(owned), group_remaining=group(child.pid))
    save()
    assert rc == 0 and not row.get('timeout') and row['pid_gone'] and not row['group_remaining'], (label, row)

try:
    save()
    e['readonly_extra_before']={p:sha(p) for p in T['readonly_extra_paths']}
    paths=[*T['mutable_objects'],*[p+'.d' for p in T['mutable_objects']],*T['archive_recipes'],*[
        p for p in T['protected'] if pathlib.Path(p).name in ('managed-entry','managed.map')]]
    for index,path in enumerate(paths):
        if not pathlib.Path(path).exists():
            assert path in T['absent_before']; continue
        backup=out/'before'/(str(index)+'-'+pathlib.Path(path).name)
        shutil.copy2(path,backup); assert sha(path)==sha(backup)
        e['backups'][path]={'path':str(backup),'sha256':sha(backup)}
    origin_deps_before=dict(P['pins'])
    for path in T['objects']: origin_deps_before.update(depfiles(T['old_helper_dep'] if path==T['old_helper_object'] else path+'.d'))
    e['origin_dependencies_before_production_compile']=origin_deps_before
    save()
    run('build-shared-and-authority-libraries',C['cmake_argv'],P['root'],900)
    stable_originals(after=True); source()
    for path,h in origin_deps_before.items(): assert sha(path)==h,('compile input drift',path)
    log=(out/'build-shared-and-authority-libraries.log').read_text()
    compiled=[line.split('Building CXX object',1)[1].strip() for line in log.splitlines() if 'Building CXX object' in line]
    expected={pathlib.Path(path).name for path in T['mutable_objects']}
    assert len(compiled)==2 and {pathlib.Path(path).name for path in compiled}==expected,('unexpected compile scope',compiled)
    for path,item in T['mutable_objects'].items():
        assert pathlib.Path(path).is_file()
        if item['existed_before']: assert pathlib.Path(path).stat().st_mtime_ns!=item['before_mtime_ns']
    archive_proofs={}
    for path,item in T['archive_recipes'].items():
        assert sha(item['recipe'])==item['recipe_sha256']
        expected_members={name:sha(obj) for obj,name in item['objects'].items()}
        actual=ar_members(path); assert actual==expected_members and list(actual)==list(expected_members),('archive payload/order mismatch',path)
        archive_proofs[path]={'sha256':sha(path),'members':actual,'formal_linked':path in T['archives']}
    e['archive_member_proofs']=archive_proofs
    current_deps={}
    for path,item in T['mutable_objects'].items():
        deps=depfiles(path+'.d'); assert item['source'] in deps
        if item['required_header']: assert item['required_header'] in deps
        current_deps[path]=deps
    dep_before=dict(P['pins'])
    for path in T['objects']:
        if path!=T['old_helper_object']: dep_before.update(depfiles(path+'.d'))
    # Retained origin uses the sealed V23 actual helper MMD; inherited J256 full-MD stays separately protected.
    inherited_helper_dependencies = depfiles(T['old_helper_dep'])
    dep_before.update(inherited_helper_dependencies)
    dep_before[str(HERE/'managed-hot-entry.cpp')]=sha(HERE/'managed-hot-entry.cpp')
    e['dependencies_before_helper_compile']=dep_before
    run('compile-independent-j64-helper',expand(C['compile_helper']['argv']),C['compile_helper']['cwd'],180)
    helper_dependency_file = out/'managed-helper.d'
    actual_helper_dependencies = depfiles(helper_dependency_file)
    helper_dependency_sha256 = sha(helper_dependency_file)
    helper_source = str(HERE/'managed-hot-entry.cpp')
    assert actual_helper_dependencies.get(helper_source) == P['pins'][helper_source]
    assert str(pathlib.Path(P['root'])/'services/lobby/include/lobby/LobbyAuthority.h') in actual_helper_dependencies, 'Current unchanged AH header absent from actual helper MMD'
    allowed_helper_dependencies = {**inherited_helper_dependencies, **P['pins']}
    uncovered = [p for p,h in actual_helper_dependencies.items() if p != helper_source and allowed_helper_dependencies.get(p) != h]
    assert not uncovered, ('Actual helper dependency outside frozen V23 actual MMD/Ppins', uncovered[:20])
    e.update(actual_helper_dependency_file=str(helper_dependency_file),
             actual_helper_dependency_file_sha256=helper_dependency_sha256,
             actual_helper_dependencies=actual_helper_dependencies)
    save()
    assert sha(helper_dependency_file) == helper_dependency_sha256 and depfiles(helper_dependency_file) == actual_helper_dependencies, 'Helper MMD/dependencies changed before link'
    run('link-independent-j64-helper',expand(C['link']['argv']),C['link']['cwd'],120)
    assert sha(helper_dependency_file) == helper_dependency_sha256 and depfiles(helper_dependency_file) == actual_helper_dependencies, 'Helper MMD/dependencies changed after link'
    loads={}
    for line in (out/'managed.map').read_text().splitlines():
        if not line.startswith('LOAD '): continue
        p=pathlib.Path(line[5:].strip())
        if not p.is_absolute(): p=pathlib.Path(C['link']['cwd'])/p
        p=p.resolve()
        if p.is_file(): loads[str(p)]=sha(p)
    actual_ar={p:h for p,h in loads.items() if pathlib.Path(p).suffix=='.a'}
    assert set(actual_ar)==set(T['archives'])
    for path,h in T['archives'].items():
        assert actual_ar[path]==(archive_proofs[path]['sha256'] if path in archive_proofs else h)
    assert str(out/'managed-helper.o') in loads and T['old_helper_object'] not in loads
    assert all(path not in loads for path in T['extra_archives']), 'Retained Service is unlinked'
    objects={p:sha(p) for p in T['objects'] if p!=T['old_helper_object']}
    objects[str(out/'managed-helper.o')]=sha(out/'managed-helper.o'); assert len(objects)==53
    run('readelf-dynamic',['/usr/bin/readelf','-dW',str(out/'managed-entry')],P['root'],30)
    run('ldd',['/usr/bin/ldd',str(out/'managed-entry')],P['root'],30)
    dsos={}
    for line in (out/'ldd.log').read_text().splitlines():
        assert 'not found' not in line
        m=re.search(r'=>\s+(/\S+)',line) or re.match(r'\s*(/\S+)',line)
        if m:
            p=pathlib.Path(m.group(1)).resolve(); dsos[str(p)]=sha(p)
    assert dsos==T['DSOs']
    dep_after=dict(P['pins'])
    for path in T['objects']:
        if path!=T['old_helper_object']: dep_after.update(depfiles(path+'.d'))
    dep_after.update(depfiles(T['old_helper_dep']))
    dep_after[str(HERE/'managed-hot-entry.cpp')]=sha(HERE/'managed-hot-entry.cpp')
    assert dep_after==dep_before
    for path,h in origin_deps_before.items(): assert sha(path)==h
    for deps in current_deps.values():
        for path,h in deps.items(): assert sha(path)==h
    for backup in e['backups'].values(): assert sha(backup['path'])==backup['sha256']
    stable_originals(after=True); source(); assert sha(PLAN)==e['plan_sha']
    assert e['readonly_extra_before']=={p:sha(p) for p in T['readonly_extra_paths']}
    rows=json.loads((pathlib.Path(T['build'])/'compile_commands.json').read_text())
    compile_rows=[]; wanted=set(T['objects'])-{T['old_helper_object']}; extra=[]
    for row in rows:
        argv=shlex.split(row['command']) if 'command' in row else row['arguments']
        if '-o' not in argv: continue
        obj=pathlib.Path(argv[argv.index('-o')+1])
        if not obj.is_absolute(): obj=pathlib.Path(row['directory'])/obj
        obj=str(obj.resolve())
        record={'source':row['file'],'object':obj,'argv':argv,'cwd':row['directory']}
        if obj in wanted: compile_rows.append(record)
        elif obj in T['mutable_objects']: extra.append(record)
    assert len(compile_rows)==52 and not extra
    compile_rows.append({'source':str(HERE/'managed-hot-entry.cpp'),'object':str(out/'managed-helper.o'),
                         'argv':expand(C['compile_helper']['argv']),'cwd':C['compile_helper']['cwd']})
    e.update(status='BUILT_NOT_RUN',fresh_TU_count=53,complete_linked_TUs=53,
             current_production_TU_count=2,current_new_helper_TU_count=1,current_linked_TU_count=3,
             unlinked_new_service_TU_count=0,all_repo_objects_from_fresh_build=True,ELF=str(out/'managed-entry'),ELF_sha=sha(out/'managed-entry'),
             source_stable=True,original_J256_helper_and_ELF_unchanged=True,prior_evidence_unchanged=True,
             objects=objects,compile_rows=compile_rows,extra_service_compile_rows=extra,
             extra_service_object_sha={p:sha(p) for p in T['extra_objects']},
             map_LOAD_SHA=loads,DSOs=dsos,dependencies=dep_after,actual_current_compile_executions=3,
             actual_cmake_compile_lines=compiled,complete_fresh_closure=True,
             complete_closure_origin='50 retained V23 objects (including RoomIngress and18Shared members) + 2 current linked AH/Atomic TUs + 1 freshly compiled exact J64 helper =53; existing Service TU/AR is retained read-only and unlinked',
             helper_dependency_provenance='Old origin guard uses sealed V23 actual helper MMD; current helper emits MMD with current AH-header membership, frozen V23 actual MMD/Ppins coverage and pre/post-link hash checks; inherited original J256 full-MD remains protected')
except Exception as error:
    e.update(status='FAILED_PRESERVED_NO_RETRY',error=str(error)); raise
finally:
    e.update(fd_after=len(list(pathlib.Path('/proc/self/fd').iterdir())),
             threads_after=len(list(pathlib.Path('/proc/self/task').iterdir())))
    e['parent_resources_stable']=e['fd_after']==fd_before and e['threads_after']==threads_before
    save()
print(json.dumps({'status':e['status'],'ELF':e['ELF'],'ELF_sha':e['ELF_sha'],
                  'linked_closure':e['complete_linked_TUs'],'current_compile_executions':e['actual_current_compile_executions'],'retained_linked':e['retained_compatible_TU_count']}))

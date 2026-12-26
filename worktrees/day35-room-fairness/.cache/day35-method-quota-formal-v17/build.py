#!/usr/bin/env python3
"""Incremental Release only: current Co/Client/helper over the proven fresh v16 closure."""
import argparse, hashlib, json, os, pathlib, re, shlex, shutil, signal, subprocess
HERE=pathlib.Path(__file__).resolve().parent
PLAN=HERE/'plan.json'
P=json.loads(PLAN.read_text())
T=json.loads((HERE/'baseline-release.json').read_text())
def sha(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def git(*args): return subprocess.check_output(['git',*args],cwd=P['root'],text=True).strip()
def prepared():
    for p,h in P['pins'].items(): assert sha(p)==h,('input drift',p)
def guard():
    assert P['source_commit'] and git('rev-parse','HEAD')==P['source_commit']
    assert not git('status','--porcelain','--untracked-files=no')
    prepared()
def baseline():
    for p,v in T['objects'].items(): assert sha(p)==v['sha256'] and pathlib.Path(p).stat().st_mtime_ns==v['mtime_ns'],('baseline object drift',p)
    for kind in ('archives','flags'):
        for p,h in T[kind].items(): assert sha(p)==h,('baseline drift',p)
    assert sha(T['ELF'])==T['ELF_sha256'] and sha(T['map'])==T['map_sha256']
    assert sha(T['successful_v16_evidence'])==T['successful_v16_evidence_sha256']
def retained():
    for p,v in T['retained_objects'].items(): assert sha(p)==v['sha256'] and pathlib.Path(p).stat().st_mtime_ns==v['mtime_ns'],('unexpected production recompile',p)
    for kind in ('retained_archives','flags'):
        for p,h in T[kind].items(): assert sha(p)==h,('retained input drift',p)
    assert sha(T['successful_v16_evidence'])==T['successful_v16_evidence_sha256']
def identity(pid):
    f=(pathlib.Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()
    return {'pid':pid,'starttoken':int(f[19])}
def same(old):
    try: return identity(old['pid'])==old
    except (FileNotFoundError,ProcessLookupError): return False
def group(pid):
    result=[]
    for p in pathlib.Path('/proc').iterdir():
        if not p.name.isdigit(): continue
        try:
            if int((p/'stat').read_text().rsplit(')',1)[1].split()[2])==pid: result.append(int(p.name))
        except (FileNotFoundError,ProcessLookupError,PermissionError): pass
    return result
ap=argparse.ArgumentParser()
ap.add_argument('--bind-source')
ap.add_argument('--out')
ap.add_argument('--run',action='store_true')
a=ap.parse_args()
if a.bind_source:
    assert not P['source_commit'] and not a.run and not a.out
    prepared();baseline()
    assert git('rev-parse','HEAD')==a.bind_source and not git('status','--porcelain','--untracked-files=no')
    for f,h in P['candidate_source_pins'].items(): assert sha(pathlib.Path(P['root'])/f)==h,('candidate differs',f)
    for f,h in P['unchanged_public_header_pins'].items(): assert sha(pathlib.Path(P['root'])/f)==h,('public ABI input drift',f)
    files=[f for f in git('ls-files').splitlines() if f=='CMakeLists.txt' or f.endswith('/CMakeLists.txt') or
           (f.startswith(('shared/','domain/','services/auth/','services/match/','services/room/','services/lobby/')) and pathlib.Path(f).suffix in ('.h','.hpp','.cpp','.proto'))]
    P['pins'].update({str(pathlib.Path(P['root'])/f):sha(pathlib.Path(P['root'])/f) for f in files})
    P['source_commit']=a.bind_source
    PLAN.write_text(json.dumps(P,indent=2)+'\n')
    print(json.dumps({'status':'SOURCE_BOUND_NOT_BUILT','plan_sha':sha(PLAN)}))
    raise SystemExit(0)
assert a.run and a.out,'Separate explicit build grant required'
guard();baseline()
out=pathlib.Path(a.out).resolve()
assert out.is_relative_to(HERE) and not out.exists()
out.mkdir();before=out/'before';before.mkdir()
backup_sources=[*T['affected_objects'],*[p+'.d' for p in T['affected_objects']],*T['affected_archives'],T['ELF'],T['map']]
backups={}
for i,p in enumerate(backup_sources):
    target=before/(str(i)+'-'+pathlib.Path(p).name)
    shutil.copy2(p,target)
    assert sha(p)==sha(target)
    backups[p]={'backup':str(target),'sha256':sha(target)}
build=pathlib.Path(T['original_build'])
fd_before=len(list(pathlib.Path('/proc/self/fd').iterdir()))
threads_before=len(list(pathlib.Path('/proc/self/task').iterdir()))
e={'status':'INCREMENTAL_RELEASE_STARTED_NOT_RUN','source_commit':P['source_commit'],'plan_sha':sha(PLAN),
   'profile':P['profile'],'prepared_files':P['prepared_files'],'commands':[],'forced':False,'business_run':False,
   'formal_slo':False,'backups':backups,'original_v16_evidence_sha':T['successful_v16_evidence_sha256'],
   'fresh_TU_count':None,'planned_current_TU_count':3,'retained_compatible_TU_count':50,
   'fd_before':fd_before,'threads_before':threads_before}
def save(): (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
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
    run('build-current-three',['/usr/local/bin/cmake','--build',str(build),'--target','managed-entry','-j2'],P['root'],300)
    cache = (build / 'CMakeCache.txt').read_text()
    assert 'ARENA_ENABLE_UBSAN:BOOL=OFF' in cache
    objects, dependencies, compile_rows = {}, {}, []
    for item in json.loads((build / 'compile_commands.json').read_text()):
        argv = item.get('arguments') or shlex.split(item['command'])
        obj = pathlib.Path(argv[argv.index('-o') + 1])
        if not obj.is_absolute():
            obj = pathlib.Path(item['directory']) / obj
        obj = obj.resolve()
        if not obj.exists():
            continue
        assert obj.is_relative_to(build) and '-O3' in argv and '-DNDEBUG' in argv
        assert not any('fsanitize' in v or v in ('-O2', '-g') for v in argv)
        objects[str(obj)] = sha(obj)
        compile_rows.append({'source': item['file'], 'object': str(obj), 'argv': argv, 'cwd': item['directory']})
        dep = pathlib.Path(str(obj) + '.d')
        assert dep.is_file(), ('missing actual depfile', dep)
        for value in shlex.split(dep.read_text().replace('\\\n', '').split(':', 1)[1]):
            path = pathlib.Path(value)
            if not path.is_absolute():
                path = pathlib.Path(item['directory']) / path
            path = path.resolve()
            if path.is_file() and (path.is_relative_to(pathlib.Path(P['root'])) or path.is_relative_to(HERE)):
                dependencies[str(path)] = sha(path)
    assert any(row['source'].endswith('/managed-hot-entry.cpp') for row in compile_rows)
    for name in ['LobbyAuthority.cpp', 'RoomIngress.cpp', 'RoomCoordinator.cpp', 'RoomClient.cpp',
                 'RoomWorker.cpp', 'RoomMigration.cpp', 'AtomicJournal.cpp']:
        assert any(pathlib.Path(row['source']).name == name for row in compile_rows), ('not freshly compiled', name)
    map_loads = {}
    for line in (build / 'managed.map').read_text().splitlines():
        if not line.startswith('LOAD '):
            continue
        path = pathlib.Path(line[5:].strip())
        if not path.is_absolute():
            path = build / path
        path = path.resolve()
        if path.is_file():
            if path.suffix in ('.a', '.o') and path.is_relative_to(pathlib.Path(P['root']).parent.parent.parent):
                assert path.is_relative_to(build), ('stale repo object/archive', path)
            map_loads[str(path)] = sha(path)
    assert any(p.endswith('/libarena_lobby_authority.a') for p in map_loads)
    exe = build / 'managed-entry'
    run('readelf-dynamic', ['/usr/bin/readelf', '-dW', str(exe)], P['root'], 30)
    run('ldd', ['/usr/bin/ldd', str(exe)], P['root'], 30)
    dsos = {}
    for line in (out / 'ldd.log').read_text().splitlines():
        assert 'not found' not in line
        m = re.search(r'=>\s+(/\S+)', line) or re.match(r'\s*(/\S+)', line)
        if m:
            p = pathlib.Path(m.group(1)).resolve()
            dsos[str(p)] = sha(p)
    guard()
    assert sha(PLAN) == e['plan_sha']
    e.update(status='BUILT_NOT_RUN', ELF=str(exe), ELF_sha=sha(exe), source_stable=True,
             fresh_TU_count=len(objects), all_repo_objects_from_fresh_build=True,
             objects=objects, compile_rows=compile_rows, dependencies=dependencies,
             map_LOAD_SHA=map_loads, DSOs=dsos, physical_run_performed=False)
    retained()
    assert len(objects)==53 and set(objects)==set(T['objects'])
    actual=[]
    for p,v in T['affected_objects'].items():
        assert pathlib.Path(p).stat().st_mtime_ns!=v['mtime_ns'],('expected header user was not recompiled',p)
        actual.append(v['source'])
    log=(out/'build-current-three.log').read_text()
    assert 'Building CXX object' in log and 'managed-hot-entry.cpp.o' in log
    for p,v in backups.items(): assert sha(v['backup'])==v['sha256']
    e.update(current_recompiled_TU_count=len(actual),current_recompiled_sources=actual,
             retained_compatible_TU_count=50,complete_fresh_closure=True,
             complete_closure_origin='50 compatible d0f3 fresh objects plus 3 current header-dependent objects; not 53 new compiles',
             retained_stable=True,prior_evidence_unchanged=True)
except Exception as error:
    e.update(status='FAILED_PRESERVED_NO_RETRY',error=str(error))
    raise
finally:
    e.update(fd_after=len(list(pathlib.Path('/proc/self/fd').iterdir())),
             threads_after=len(list(pathlib.Path('/proc/self/task').iterdir())))
    e['parent_resources_stable']=e['fd_after']==fd_before and e['threads_after']==threads_before
    save()
print(json.dumps({'status':e['status'],'ELF':e['ELF'],'ELF_sha':e['ELF_sha'],
                  'complete_TUs':e['fresh_TU_count'],'current_TUs':e['current_recompiled_TU_count'],'retained_TUs':50}))

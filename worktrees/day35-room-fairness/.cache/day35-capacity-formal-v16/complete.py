#!/usr/bin/env python3
"""Complete only the previously failed helper TU/link in the original fresh CMake tree."""
import argparse, hashlib, json, os, pathlib, re, shlex, signal, subprocess
HERE = pathlib.Path(__file__).resolve().parent
PLAN = HERE / 'plan.json'
P = json.loads(PLAN.read_text())
RETAINED = HERE / 'retained-production.json'
T = json.loads(RETAINED.read_text())
def sha(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def guard():
    assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=P['root'],text=True).strip() == P['source_commit'] == T['source_commit']
    assert not subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=P['root'],text=True).strip()
    for p, expected in P['pins'].items():
        assert sha(p) == expected, ('changed input',p)
def retained():
    for kind in ('objects','archives','flags'):
        for p, expected in T[kind].items():
            assert sha(p) == expected, ('retained production drift',kind,p)
    assert sha(pathlib.Path(T['original_build'])/'evidence.json') == T['original_failed_evidence_sha']
def identity(pid):
    f=(pathlib.Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()
    return {'pid':pid,'starttoken':int(f[19])}
def same(old):
    try: return identity(old['pid']) == old
    except (FileNotFoundError,ProcessLookupError): return False
def group(pid):
    found=[]
    for p in pathlib.Path('/proc').iterdir():
        if not p.name.isdigit(): continue
        try:
            if int((p/'stat').read_text().rsplit(')',1)[1].split()[2]) == pid: found.append(int(p.name))
        except (FileNotFoundError,ProcessLookupError,PermissionError): pass
    return found
ap=argparse.ArgumentParser()
ap.add_argument('--out',required=True)
ap.add_argument('--run',action='store_true')
a=ap.parse_args()
assert a.run,'Explicit --run grant required'
out=pathlib.Path(a.out).resolve()
assert out.is_relative_to(HERE) and not out.exists(),'New completion evidence directory required'
guard();retained()
build=pathlib.Path(T['original_build'])/'cmake-build'
out.mkdir()
fd_before=len(list(pathlib.Path('/proc/self/fd').iterdir()))
threads_before=len(list(pathlib.Path('/proc/self/task').iterdir()))
e={'status':'CONTINUATION_STARTED_NOT_RUN','source_commit':P['source_commit'],'plan_sha':sha(PLAN),
   'business_run':False,'formal_slo':False,'forced':False,'commands':[],'profile':P['profile'],
   'prepared_files':P['prepared_files'],'fd_before':fd_before,'threads_before':threads_before,
   'fresh_TU_count':None,'newly_compiled_TU_count':1,'retained_production_TU_count':len(T['objects']),
   'original_fresh_build':T['original_build'],'original_failure_evidence_sha':T['original_failed_evidence_sha'],
   'original_plan_sha':T['original_plan_sha'],'retained_before':T}
def save():
    (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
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
    run('finish-helper-link', ['/usr/local/bin/cmake','--build',str(build),'--target','managed-entry','-j2'],P['root'],180)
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
    actual_new=set(objects)-set(T['objects'])
    helper=[p for p in actual_new if '/managed-entry.dir/' in p]
    assert len(actual_new)==len(helper)==1, ('unexpected new objects',actual_new)
    assert set(objects)==set(T['objects'])|set(helper)
    e.update(newly_compiled_TU_count=1, retained_production_stable=True,
             fresh_TU_count=len(objects), complete_fresh_closure=True,
             original_failure_evidence_unchanged=True)
except Exception as error:
    e.update(status='FAILED_PRESERVED_NO_RETRY',error=str(error))
    raise
finally:
    e.update(fd_after=len(list(pathlib.Path('/proc/self/fd').iterdir())),
             threads_after=len(list(pathlib.Path('/proc/self/task').iterdir())))
    e['parent_resources_stable']=e['fd_after']==fd_before and e['threads_after']==threads_before
    save()
print(json.dumps({'status':e['status'],'ELF':e['ELF'],'ELF_sha':e['ELF_sha'],
                  'fresh_TUs_complete_closure':e['fresh_TU_count'],'new_TUs':1,
                  'retained_TUs':e['retained_production_TU_count']}))

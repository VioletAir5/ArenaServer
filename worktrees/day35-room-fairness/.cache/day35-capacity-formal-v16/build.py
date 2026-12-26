#!/usr/bin/env python3
"""Fresh CMake Release target closure only; no component business execution."""
import argparse, datetime, hashlib, json, os, pathlib, re, shlex, signal, subprocess
HERE = pathlib.Path(__file__).resolve().parent
PLAN = HERE / 'plan.json'
P = json.loads(PLAN.read_text())
def sha(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def git(*args):
    return subprocess.check_output(['git', *args], cwd=P['root'], text=True).strip()
def guard():
    assert P['source_commit'], 'Root must bind the actual tested integrated commit first'
    assert git('rev-parse', 'HEAD') == P['source_commit']
    assert not git('status', '--porcelain', '--untracked-files=no')
    for p, expected in P['pins'].items():
        assert sha(p) == expected, ('changed input', p)
def identity(pid):
    f = (pathlib.Path('/proc') / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()
    return {'pid': pid, 'starttoken': int(f[19])}
def same(old):
    try:
        return identity(old['pid']) == old
    except (FileNotFoundError, ProcessLookupError):
        return False
def group(pid):
    result = []
    for p in pathlib.Path('/proc').iterdir():
        if not p.name.isdigit():
            continue
        try:
            if int((p / 'stat').read_text().rsplit(')', 1)[1].split()[2]) == pid:
                result.append(int(p.name))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            pass
    return result
ap = argparse.ArgumentParser()
ap.add_argument('--bind-source')
ap.add_argument('--out')
ap.add_argument('--run', action='store_true')
a = ap.parse_args()
if a.bind_source:
    assert not a.run and not a.out and not P['source_commit'], 'Binding is explicit and one-time'
    for path, expected in P['pins'].items():
        assert sha(path) == expected, ('changed prepared input', path)
    assert git('rev-parse', 'HEAD') == a.bind_source
    assert not git('status', '--porcelain', '--untracked-files=no')
    paths = git('ls-files').splitlines()
    relevant = [v for v in paths if v == 'CMakeLists.txt' or v.endswith('/CMakeLists.txt')
                or (v.startswith(('shared/', 'domain/', 'services/auth/', 'services/match/', 'services/room/', 'services/lobby/'))
                    and pathlib.Path(v).suffix in ('.cpp', '.h', '.hpp', '.proto'))]
    P['source_commit'] = a.bind_source
    P['pins'].update({str(pathlib.Path(P['root']) / v): sha(pathlib.Path(P['root']) / v) for v in relevant})
    PLAN.write_text(json.dumps(P, indent=2) + '\n')
    print(json.dumps({'status': 'SOURCE_BOUND_NOT_BUILT', 'source_commit': a.bind_source, 'plan_sha': sha(PLAN), 'source_pin_count': len(relevant)}))
    raise SystemExit(0)
assert a.run and a.out, 'Build requires explicit --run --out NEW_DIRECTORY'
out = pathlib.Path(a.out).resolve()
assert out.is_relative_to(HERE) and not out.exists(), 'New private build output required'
guard()
out.mkdir()
fd_before = len(list(pathlib.Path('/proc/self/fd').iterdir()))
threads_before = len(list(pathlib.Path('/proc/self/task').iterdir()))
e = {'status': 'BUILD_STARTED_NOT_RUN', 'source_commit': P['source_commit'], 'plan_sha': sha(PLAN),
     'fresh_TU_count': None, 'business_run': False, 'formal_slo': False, 'commands': [], 'forced': False,
     'profile': P['profile'], 'prepared_files': P['prepared_files'],
     'fd_before': fd_before, 'threads_before': threads_before}
def save():
    (out / 'evidence.json').write_text(json.dumps(e, indent=2) + '\n')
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
    run('configure', ['/usr/local/bin/cmake', '-S', str(HERE / 'cmake'), '-B', str(out / 'cmake-build'),
                     '-DCMAKE_BUILD_TYPE=Release', '-DCMAKE_CXX_COMPILER=/usr/bin/g++-15',
                     '-DCMAKE_CXX_FLAGS_RELEASE=-O3 -DNDEBUG', '-DARENA_ENABLE_UBSAN=OFF'], P['root'], 120)
    build = out / 'cmake-build'
    run('build-managed', ['/usr/local/bin/cmake', '--build', str(build), '--target', 'managed-entry', '-j2'], P['root'], 900)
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
except Exception as error:
    e.update(status='FAILED_PRESERVED_NO_RETRY', error=str(error))
    raise
finally:
    e.update(fd_after=len(list(pathlib.Path('/proc/self/fd').iterdir())),
             threads_after=len(list(pathlib.Path('/proc/self/task').iterdir())))
    e['parent_resources_stable'] = e['fd_after'] == fd_before and e['threads_after'] == threads_before
    save()
print(json.dumps({'status': e['status'], 'ELF': e['ELF'], 'ELF_sha': e['ELF_sha'],
                  'fresh_TUs': e['fresh_TU_count'], 'parent_resources_stable': e['parent_resources_stable']}))

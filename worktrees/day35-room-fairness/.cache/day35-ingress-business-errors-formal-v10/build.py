#!/usr/bin/env python3
"""Build only the one ordinary uninstrumented helper TU; never run business."""
import argparse, hashlib, json, os, pathlib, re, shlex, shutil, signal, subprocess
HERE = pathlib.Path(__file__).resolve().parent
PLAN = HERE / 'plan.json'
P = json.loads(PLAN.read_text())
def sha(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def git(*args):
    return subprocess.check_output(['git', *args], cwd=P['root'], text=True).strip()
def guard():
    assert git('rev-parse', 'HEAD') == P['source_commit']
    assert not git('status', '--porcelain', '--untracked-files=no')
    for p, expected in P['pins'].items():
        assert sha(p) == expected, ('changed input', p)
def identity(pid):
    p = pathlib.Path('/proc') / str(pid)
    f = (p / 'stat').read_text().rsplit(')', 1)[1].split()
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
def ar_members(path):
    raw = pathlib.Path(path).read_bytes()
    assert raw[:8] == b'!<arch>\n'
    at, strings, result = 8, b'', {}
    while at + 60 <= len(raw):
        h = raw[at:at + 60]
        assert h[58:60] == b'`\n'
        name, size = h[:16].decode().strip(), int(h[48:58])
        data = raw[at + 60:at + 60 + size]
        if name == '//':
            strings = data
        elif name not in ['/', '/SYM64/']:
            name = strings[int(name[1:]):].split(b'/\n', 1)[0].decode() if name.startswith('/') and name[1:].isdigit() else name.rstrip('/')
            assert name not in result
            result[name] = hashlib.sha256(data).hexdigest()
        at += 60 + size + size % 2
    return result
ap = argparse.ArgumentParser()
ap.add_argument('--out', required=True)
a = ap.parse_args()
out = pathlib.Path(a.out).resolve()
assert out.is_relative_to(HERE) and not out.exists(), 'New private output directory required'
guard()
out.mkdir()
e = {'status': 'BUILD_STARTED_NOT_RUN', 'source_commit': P['source_commit'], 'plan_sha': sha(PLAN), 'fresh_TU_count': 1, 'business_run': False, 'formal_slo': False, 'commands': [], 'forced': False}
def save():
    (out / 'evidence.json').write_text(json.dumps(e, indent=2) + '\n')
def expand(argv):
    return [v.replace('<OUT>', str(out)) for v in argv]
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
    assert len(P['compile']) == 1
    for unit in P['compile']:
        argv = expand(unit['argv'])
        assert '-O3' in argv and '-DNDEBUG' in argv
        assert not any('fsanitize' in v or v == '-g' for v in argv)
        run(unit['label'], argv, unit['cwd'], 180)
    for item in P['private_archives']:
        private = out / pathlib.Path(item['original']).name
        shutil.copy2(item['original'], private)
        run(item['label'] + '-ar', ['/usr/bin/ar', 'r', str(private), str(out / item['replace_member'])], P['root'])
        run(item['label'] + '-ranlib', ['/usr/bin/ranlib', str(private)], P['root'])
        expected = dict(item['members'])
        expected[item['replace_member']] = sha(out / item['replace_member'])
        assert ar_members(private) == expected, ('full archive mismatch', private)
    run('link-managed', expand(P['link']['argv']), P['link']['cwd'], 120)
    mapping = (out / 'managed.map').read_text()
    loads = []
    for line in mapping.splitlines():
        if line.startswith('LOAD '):
            path = pathlib.Path(line[5:].strip())
            if not path.is_absolute():
                path = pathlib.Path(P['link']['cwd']) / path
            if path.is_file():
                loads.append(path.resolve())
    expected = [pathlib.Path(v).resolve() for v in expand(P['expected_archives'])]
    assert all(p in loads for p in expected), 'Missing actual map LOAD'
    for p in loads:
        if p.suffix == '.a' and p.is_relative_to(pathlib.Path(P['root']).parent.parent.parent):
            assert p in expected, ('unexpected private/repo archive', p)
    core = P['core_archive']
    assert core + '(OnlineRegistry.cpp.o)' in mapping, 'Current Registry member not extracted'
    exe = out / 'managed-entry'
    run('readelf-dynamic', ['/usr/bin/readelf', '-dW', str(exe)], P['root'], 30)
    run('ldd', ['/usr/bin/ldd', str(exe)], P['root'], 30)
    actual_dsos = {}
    for line in (out / 'ldd.log').read_text().splitlines():
        assert 'not found' not in line
        m = re.search(r'=>\s+(/\S+)', line) or re.match(r'\s*(/\S+)', line)
        if m:
            path = pathlib.Path(m.group(1)).resolve()
            actual_dsos[str(path)] = sha(path)
    assert actual_dsos == P['DSOs'], ('Actual DSO mismatch', actual_dsos)
    deps = {}
    for unit in P['compile']:
        d = out / unit['depfile']
        text = d.read_text().replace('\\\n', '')
        for path in shlex.split(text.split(':', 1)[1]):
            deps[str(pathlib.Path(path).resolve())] = sha(path)
    guard()
    assert sha(PLAN) == e['plan_sha'], 'Plan changed during build'
    e.update(status='BUILT_NOT_RUN', ELF=str(exe), ELF_sha=sha(exe), source_stable=True, dependencies=deps, map_LOAD_SHA={str(p): sha(p) for p in loads}, DSOs=actual_dsos, physical_run_performed=False, profile=P['profile'], prepared_files=P['prepared_files'])
except Exception as error:
    e.update(status='FAILED_PRESERVED_NO_RETRY', error=str(error))
    save()
    raise
save()
print(json.dumps({'status': e['status'], 'ELF': e['ELF'], 'ELF_sha': e['ELF_sha'], 'fresh_TUs': 1}))

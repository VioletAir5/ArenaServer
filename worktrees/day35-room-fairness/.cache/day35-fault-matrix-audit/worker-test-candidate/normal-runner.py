#!/usr/bin/env python3
import argparse, hashlib, json, os, pathlib, shlex, signal, subprocess, time
ROOT = pathlib.Path(__file__).resolve().parent
PLAN_PATH = ROOT / 'plan.json'
P = json.loads(PLAN_PATH.read_text())
def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def git(root, *args):
    return subprocess.check_output(['git', *args], cwd=root, text=True).strip()
def guard():
    assert git(P['candidate_root'], 'rev-parse', 'HEAD') == P['base']
    assert git(P['candidate_root'], 'diff', '--name-only') == P['allowed_delta']
    assert not git(P['candidate_root'], 'diff', '--cached', '--name-only')
    assert sha(P['source']) == P['source_sha']
    for path, expected in P['pins'].items():
        assert sha(path) == expected, ('changed input', path)
def identity(pid):
    proc = pathlib.Path('/proc') / str(pid)
    fields = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
    return {'pid': pid, 'starttoken': int(fields[19]), 'exe': os.readlink(proc / 'exe')}
def same(old):
    try:
        return identity(old['pid']) == old
    except (FileNotFoundError, ProcessLookupError):
        return False
ap = argparse.ArgumentParser()
ap.add_argument('--mode', choices=['build', 'run'], required=True)
ap.add_argument('--out', required=True)
a = ap.parse_args()
out = pathlib.Path(a.out).resolve()
if a.mode == 'build':
    assert not out.exists(), 'Use a new output directory'
    guard()
    assert git(P['canonical'], 'rev-parse', 'HEAD') == P['base']
    assert not git(P['canonical'], 'status', '--porcelain', '--untracked-files=no')
    out.mkdir(parents=True)
    obj, exe = out / 'RoomWorkerTest.o', out / 'worker-fault-tests'
    compile_argv = [P['source'] if x == P['old_source'] else x for x in P['compile']]
    compile_argv[compile_argv.index('-o') + 1] = str(obj)
    compile_argv += ['-MMD', '-MF', str(out / 'RoomWorkerTest.d')]
    link = [str(obj) if x == P['old_test_object'] else x for x in P['link']]
    link[link.index('-o') + 1] = str(exe)
    evidence = {'state': 'BUILD_STARTED_NOT_RUN', 'plan_sha': sha(PLAN_PATH), 'source_sha': sha(P['source']), 'commands': []}
    for label, argv, seconds in [('compile-test', compile_argv, 120), ('link-test', link, 90)]:
        with (out / (label + '.log')).open('wb') as log:
            rc = subprocess.run(argv, cwd=P['cwd'], stdout=log, stderr=subprocess.STDOUT, timeout=seconds).returncode
        evidence['commands'].append({'label': label, 'argv': argv, 'cwd': P['cwd'], 'rc': rc})
        (out / 'build.json').write_text(json.dumps(evidence, indent=2) + '\n')
        assert rc == 0, (label, rc)
    dep = (out / 'RoomWorkerTest.d').read_text().replace('\\\n', '')
    files = shlex.split(dep.split(':', 1)[1])
    evidence['actual_test_dependency_pins'] = {f: sha(f) for f in files}
    guard()
    evidence.update(state='BUILT_NOT_RUN', binary=str(exe), binary_sha=sha(exe))
    (out / 'build.json').write_text(json.dumps(evidence, indent=2) + '\n')
    print(json.dumps({'state': evidence['state'], 'binary': str(exe)}))
else:
    guard()
    e = json.loads((out / 'build.json').read_text())
    assert e['state'] == 'BUILT_NOT_RUN' and e['plan_sha'] == sha(PLAN_PATH)
    assert sha(e['binary']) == e['binary_sha']
    for path, expected in e['actual_test_dependency_pins'].items():
        assert sha(path) == expected, ('changed dependency', path)
    assert not (out / 'run.json').exists(), 'Never silently repeat a run'
    argv = [e['binary'], '--gtest_filter=RoomWorker.*', '--gtest_output=json:' + str(out / 'gtest.json')]
    with (out / 'tests.log').open('wb') as log:
        child = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        owned = identity(child.pid)
        result = {'state': 'RUNNING', 'identity': owned, 'argv': argv, 'forced': False}
        (out / 'run.json').write_text(json.dumps(result, indent=2) + '\n')
        try:
            rc = child.wait(timeout=70)
        except subprocess.TimeoutExpired:
            result['forced'] = True
            if same(owned):
                os.killpg(child.pid, signal.SIGTERM)
            try:
                rc = child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                rc = None
        result.update(rc=rc, identity_gone=not same(owned), state='FAILED_PRESERVED')
    try:
        if rc == 0 and not result['forced']:
            report = json.loads((out / 'gtest.json').read_text())
            actual = [case['name'] for suite in report['testsuites'] for case in suite['testsuite']]
            result['gtest_counts'] = {k: report[k] for k in ['tests', 'failures', 'disabled', 'errors']}
            assert sorted(actual) == sorted(P['expected_names'])
            assert report['tests'] == 32 and report['failures'] == 0 and report['disabled'] == 0 and report['errors'] == 0
            guard()
            result['state'] = 'PASS32_ORDINARY_NOT_FORMAL'
    except Exception as error:
        result['error'] = str(error)
    (out / 'run.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result))
    raise SystemExit(0 if result['state'] == 'PASS32_ORDINARY_NOT_FORMAL' else 1)

#!/usr/bin/env python3
"""Three-suite existing Debug/UBSan validation for four changed source TUs. Preparation never runs products.
Requires Root-reviewed binding, explicit mirror, and separate execute grant.
"""
from pathlib import Path
import argparse, datetime, hashlib, json, os, re, shlex, shutil
import signal, subprocess, time, traceback
import xml.etree.ElementTree as ET
ROOT = Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
SOURCE = Path('/home/wzt/ArenaServer/.cache/worktrees/day35-data-preflight')
BUILD = ROOT / '.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
CACHE = Path(__file__).resolve().parent
BINDING = CACHE / 'normal-binding.json'
SUITES = {
    'authority': ('tests/lobby/LobbyAuthorityTest.cpp', 'tests/lobby/arena_lobby_authority_tests', 180),
    'coordinator': ('tests/lobby/RoomCoordinatorTest.cpp', 'tests/lobby/arena_lobby_room_coordinator_tests', 180),
    'service': ('tests/lobby/LobbyServiceTest.cpp', 'tests/lobby/arena_lobby_service_tests', 120),
}
def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def save(path, value):
    Path(path).write_text(json.dumps(value, indent=2) + '\n')
def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()
def identity(pid):
    try:
        fields = Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()
        return {'pid': int(pid), 'starttoken': int(fields[19]), 'pgid': int(fields[2])}
    except (OSError, ValueError, IndexError):
        return None
# Reused prior runner's birth token and process-group ownership checks.
def members(group):
    return [value for path in Path('/proc').iterdir() if path.name.isdecimal()
            for value in [identity(path.name)] if value and value['pgid'] == group]
def resource():
    return {'fd': len(list(Path('/proc/self/fd').iterdir())),
            'threads': len(list(Path('/proc/self/task').iterdir()))}
def deps(unit, obj):
    text = Path(str(obj) + '.d').read_text().replace('\\\n', ' ')
    return sorted({str((Path(unit['directory']) / x).resolve())
                   for x in shlex.split(text.partition(':')[2])})
def objpath(unit):
    argv = shlex.split(unit['command'])
    return (Path(unit['directory']) / argv[argv.index('-o') + 1]).resolve()
def inventory(path):
    return [a + '.' + b for a, b in re.findall(
        r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)', Path(path).read_text())]
def artifacts():
    paths = {p for glob in ['**/*.o', '**/*.a', '**/*.d'] for p in BUILD.glob(glob)}
    paths.update(BUILD / row[1] for row in SUITES.values())
    return {str(p): [p.stat().st_size, p.stat().st_mtime_ns] for p in paths if p.is_file()}
def prepare():
    binding = json.loads(BINDING.read_text())
    assert binding['status'] == 'ROOT_REVIEWED_READY_FOR_PREPARE'
    assert binding['independent_review'] and sha(binding['independent_review']) == binding['independent_review_sha256']
    assert git('rev-parse', 'HEAD') == binding['base_commit']
    pins = binding['source_pins']
    assert len(pins) == 4 and all(sha(ROOT / n) == sha(SOURCE / n) == h for n, h in pins.items())
    units = json.loads((BUILD / 'compile_commands.json').read_text())
    selected = {str(objpath(u)): u for u in units if u['file'] in {str(ROOT / n) for n in pins}}
    assert len(selected) == 4
    affected = {str(objpath(u)) for u in units if Path(str(objpath(u)) + '.d').exists()
                and set(deps(u, objpath(u))) & {str(ROOT / n) for n in pins}}
    assert affected == set(selected), ('Unexpected dependency scope', affected)
    proof = {}; backup = set(selected) | {n + '.d' for n in selected}
    metadata = [BINDING, Path(__file__), BUILD / 'compile_commands.json', BUILD / 'CMakeCache.txt', Path('/home/wzt/ArenaServer/.clang-format'), Path(binding['independent_review'])]
    assert 'CMAKE_BUILD_TYPE:STRING=Debug' in (BUILD / 'CMakeCache.txt').read_text()
    dependency_pins = {}
    for obj, unit in selected.items():
        argv = shlex.split(unit['command'])
        assert '-g' in argv and '-fsanitize=undefined' in argv
        assert not any('fsanitize=address' in x or 'fsanitize=thread' in x for x in argv)
        target = next(x for x in Path(obj).parents if x.name.endswith('.dir'))
        metadata.extend([target / 'flags.make', target / 'link.txt'])
        link = shlex.split((target / 'link.txt').read_text().splitlines()[0])
        if Path(link[0]).name in ('ar', 'gcc-ar', 'llvm-ar'):
            backup.add(str((target.parent.parent / link[2]).resolve()))
        paths = deps(unit, obj)
        assert unit['file'] in paths
        proof[obj] = {'raw_d_sha256': sha(obj + '.d'), 'resolved_dependencies': paths}
        dependency_pins.update({n: sha(n) for n in paths if Path(n).is_file()})
    inv = {k: inventory(ROOT / row[0]) for k, row in SUITES.items()}
    assert {k: len(v) for k, v in inv.items()} == binding['expected_case_counts']
    assert len(set(sum(inv.values(), []))) == sum(map(len, inv.values())) == sum(binding['expected_case_counts'].values())
    for row in SUITES.values():
        backup.add(str(BUILD / row[1]))
        metadata.append(ROOT / row[0])
    assert all(Path(n).is_file() for n in backup)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
    out = CACHE / ('normal-' + stamp)
    plan = {'out': str(out), 'head': binding['base_commit'], 'source_pins': pins,
            'selected_units': selected, 'dependency_proof': proof, 'dependency_pins': dependency_pins,
            'backups': {n: sha(n) for n in sorted(backup)}, 'inventory': inv,
            'metadata_pins': {str(n): sha(n) for n in metadata},
            'artifacts_before': artifacts(), 'status_before': git('status', '--short'),
            'diff_before_sha256': hashlib.sha256(subprocess.check_output(['git', 'diff', '--binary'], cwd=ROOT)).hexdigest()}
    path = CACHE / ('normal-plan-' + stamp + '.json')
    save(path, plan)
    print(json.dumps({'plan': str(path), 'sha256': sha(path), 'expected_compile_TUs': 4,
                      'case_counts': binding['expected_case_counts'], 'executed_tests': False}), flush=True)
def execute(path):
    plan = json.loads(path.read_text())
    assert git('rev-parse', 'HEAD') == plan['head']
    assert all(sha(n) == h for n, h in {**plan['metadata_pins'], **plan['dependency_pins'], **plan['backups']}.items())
    assert all(sha(ROOT / n) == sha(SOURCE / n) == h for n, h in plan['source_pins'].items())
    assert artifacts() == plan['artifacts_before'] and git('status', '--short') == plan['status_before']
    out = Path(plan['out']); out.mkdir()
    for name, expected in plan['backups'].items():
        target = out / 'prebuild' / Path(name).relative_to(BUILD)
        target.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(name, target)
        assert sha(target) == expected
    evidence = {'status': 'RUNNING', 'runner_identity': identity(os.getpid()), 'plan_sha256': sha(path),
                'resource_before': resource(), 'commands': [], 'actual_cases': {}}
    def run(name, argv, budget):
        row = {'name': name, 'argv': argv, 'log': str(out / (name + '.log')), 'signals': []}
        evidence['commands'].append(row); save(out / 'evidence.json', evidence)
        with Path(row['log']).open('w') as stream:
            child = subprocess.Popen(argv, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT,
                                     start_new_session=True, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
            row['identity'] = identity(child.pid)
            assert row['identity'] and row['identity']['pgid'] == child.pid
            save(out / 'evidence.json', evidence)
            print(json.dumps({'phase': name, 'identity': row['identity'], 'out': str(out)}), flush=True)
            try:
                row['rc'] = child.wait(timeout=budget)
            except subprocess.TimeoutExpired:
                row['timed_out'] = True
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    if identity(child.pid) == row['identity']:
                        os.killpg(child.pid, sig); row['signals'].append(int(sig))
                    try:
                        row['rc'] = child.wait(timeout=5); break
                    except subprocess.TimeoutExpired:
                        continue
        row['residue'] = members(child.pid); row['log_sha256'] = sha(row['log'])
        save(out / 'evidence.json', evidence)
        assert row.get('rc') == 0 and not row.get('timed_out') and not row['residue']
        assert not re.search(r'runtime error:|UndefinedBehaviorSanitizer', Path(row['log']).read_text())
        return row
    try:
        build = run('incremental_build', ['/usr/local/bin/cmake', '--build', str(BUILD), '--target',
                    'arena_lobby_authority_tests', 'arena_lobby_room_coordinator_tests', 'arena_lobby_service_tests', '--parallel', '2', '--verbose'], 600)
        compiled = [str((BUILD / line.split('Building CXX object', 1)[1].strip()).resolve())
                    for line in Path(build['log']).read_text().splitlines() if 'Building CXX object' in line]
        assert len(compiled) == len(set(compiled)) == 4 and set(compiled) == set(plan['selected_units'])
        evidence['actual_fresh_TUs'] = compiled
        evidence['fresh_MMD'] = {}
        for obj, unit in plan['selected_units'].items():
            assert Path(obj).stat().st_mtime_ns != plan['artifacts_before'][obj][1]
            paths = deps(unit, obj); assert unit['file'] in paths
            evidence['fresh_MMD'][obj] = {'raw_d_sha256': sha(obj + '.d'), 'resolved_dependencies': paths}
        for label, (_, target, budget) in SUITES.items():
            xml = out / (label + '.xml')
            run(label, [str(BUILD / target), '--gtest_output=xml:' + str(xml)], budget)
            tree = ET.parse(xml)
            names = [x.attrib['classname'] + '.' + x.attrib['name'] for x in tree.findall('.//testcase')
                     if x.attrib.get('status', 'run') == 'run']
            assert not any(tree.findall('.//' + tag) for tag in ['failure', 'error', 'skipped'])
            assert sorted(names) == sorted(plan['inventory'][label])
            evidence['actual_cases'][label] = names
            evidence[label + '_xml_sha256'] = sha(xml)
        evidence['status'] = 'FOCUSED_CURRENT_PASS'
    except BaseException:
        evidence['status'] = 'FAILED_PRESERVED'; evidence['traceback'] = traceback.format_exc()
    finally:
        evidence['resource_after'] = resource()
        evidence['owned_group_residue'] = [member for row in evidence['commands'] if row.get('identity')
                                           for member in members(row['identity']['pgid'])]
        after = artifacts(); mutable = set(plan['backups'])
        checks = {'resources_stable': evidence['resource_before'] == evidence['resource_after'],
                  'sources_stable': all(sha(ROOT / n) == sha(SOURCE / n) == h for n, h in plan['source_pins'].items()),
                  'metadata_stable': all(sha(n) == h for n, h in plan['metadata_pins'].items()),
                  'dependencies_stable': all(sha(n) == h for n, h in plan['dependency_pins'].items()),
                  'backups_preserved': all(sha(out / 'prebuild' / Path(n).relative_to(BUILD)) == h for n, h in plan['backups'].items()),
                  'unaffected_artifacts_stable': all(after.get(n) == v for n, v in plan['artifacts_before'].items() if n not in mutable),
                  'no_new_artifacts': set(after) == set(plan['artifacts_before']),
                  'head_stable': git('rev-parse', 'HEAD') == plan['head'],
                  'worktree_stable': git('status', '--short') == plan['status_before'] and hashlib.sha256(subprocess.check_output(['git', 'diff', '--binary'], cwd=ROOT)).hexdigest() == plan['diff_before_sha256'],
                  'all_groups_gone': not evidence['owned_group_residue']}
        evidence['checks'] = checks
        if not all(checks.values()): evidence['status'] = 'FAILED_PRESERVED'
        evidence['actual_unique_cases'] = len(set(sum(evidence['actual_cases'].values(), [])))
        evidence['artifacts_after'] = {n: sha(n) for n in mutable if Path(n).is_file()}
        save(out / 'evidence.json', evidence)
        print(json.dumps({'status': evidence['status'], 'out': str(out), 'sha256': sha(out / 'evidence.json'),
                          'actual_unique_cases': evidence['actual_unique_cases'], 'checks': checks}), flush=True)
    raise SystemExit(0 if evidence['status'] == 'FOCUSED_CURRENT_PASS' else 1)
if __name__ == '__main__':
    parser = argparse.ArgumentParser(); modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--prepare', action='store_true'); modes.add_argument('--execute', type=Path)
    args = parser.parse_args()
    if args.prepare: prepare()
    else: execute(args.execute.resolve())

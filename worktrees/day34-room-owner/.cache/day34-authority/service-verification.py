#!/usr/bin/env python3
"""Focused real-worker Service verification; run only after the shared build GO."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import xml.etree.ElementTree as ET

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--mode', choices=('all', 'build', 'run'), default='all')
parser.add_argument('--filter')
args = parser.parse_args()
root = Path(__file__).resolve().parents[2]
out = root / '.cache/day34-authority'
tag = 'service-' + time.strftime('%Y%m%d-%H%M%S')
report_path = out / (tag + '-evidence.json')
binary = root / 'build/tests/lobby/arena_lobby_service_tests'
report = {'tag': tag, 'started_unix': time.time(), 'mode': args.mode, 'steps': []}

def fingerprints():
    paths = {root / 'tests/lobby/LobbyServiceTest.cpp', root / 'tests/lobby/CMakeLists.txt'}
    for scope in ('services/lobby', 'services/room', 'shared'):
        paths.update(path for path in (root / scope).rglob('*')
                     if path.is_file() and (path.suffix in ('.cpp', '.h', '.proto') or path.name == 'CMakeLists.txt'))
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(paths)}

def persist():
    report_path.write_text(json.dumps(report, indent=2) + '\n')

report['head'] = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
report['source_before'] = fingerprints()
persist()
commands = []
if args.mode != 'run':
    commands.extend([('configure', ['cmake', '-S', '.', '-B', 'build'], 120),
                     ('build', ['cmake', '--build', 'build', '--parallel', '2', '--target',
                                'arena_lobby_service_tests'], 600)])
if args.mode != 'build':
    xml = out / (tag + '.xml')
    command = [str(binary), '--gtest_color=no', '--gtest_output=xml:' + str(xml)]
    if args.filter:
        command.append('--gtest_filter=' + args.filter)
    commands.append(('tests', command, 240))

for name, command, timeout in commands:
    log = out / (tag + '-' + name + '.log')
    print(json.dumps({'starting': name, 'log': str(log.relative_to(root))}), flush=True)
    start = time.monotonic()
    env = os.environ.copy()
    env['UBSAN_OPTIONS'] = 'halt_on_error=1:print_stacktrace=1'
    with log.open('w') as output:
        try:
            result = subprocess.run(command, cwd=root, stdout=output, stderr=subprocess.STDOUT,
                                    timeout=timeout, env=env)
            status = result.returncode
        except subprocess.TimeoutExpired:
            status = 'timeout'
    step = {'name': name, 'argv': command, 'exit': status,
            'seconds': time.monotonic()-start, 'log': str(log.relative_to(root))}
    report['steps'].append(step)
    report['source_after'] = fingerprints()
    report['source_stable'] = report['source_after'] == report['source_before']
    if binary.exists():
        report['binary_sha256'] = hashlib.sha256(binary.read_bytes()).hexdigest()
    if name == 'tests' and xml.exists():
        suites = ET.parse(xml).getroot()
        report['tests'] = {name: suites.attrib.get(name) for name in ('tests', 'failures', 'disabled', 'errors', 'time')}
        report['failed_cases'] = [case.attrib['name'] for case in suites.iter('testcase')
                                  if case.find('failure') is not None]
    persist()
    print(json.dumps(step), flush=True)
    if status != 0:
        print(log.read_text()[-14000:], flush=True)
        raise SystemExit(1)
    if name == 'tests':
        print(log.read_text()[-2000:], flush=True)
print(json.dumps({'passed': True, 'source_stable': report['source_stable'],
                  'evidence': str(report_path.relative_to(root))}), flush=True)
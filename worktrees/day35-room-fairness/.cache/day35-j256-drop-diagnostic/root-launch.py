#!/usr/bin/env python3
"""One explicitly approved diagnostic-only wrapper launch; overhead unmeasured, never SLO."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

C = Path(__file__).resolve().parent
COMMIT = "ae4e4db41bfee17c86954fcb8f8d75cca3f4d72c"
REPOSITORY = C.parent.parent


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def identity(pid):
    directory = Path('/proc') / str(pid)
    stat = (directory / 'stat').read_text().rsplit(')', 1)[1].split()
    status = (directory / 'status').read_text().splitlines()
    tgid = int(next(row.split()[1] for row in status if row.startswith('Tgid:')))
    try:
        executable = os.readlink(directory / 'exe')
    except FileNotFoundError:
        executable = None  # A zombie can retain its birth before wait().
    return dict(pid=pid, tgid=tgid, starttoken=int(stat[19]),
                pgid=int(stat[2]), sid=int(stat[3]), exe=executable)


def birth_gone(before):
    if before is None:
        return False
    try:
        after = identity(before['pid'])
    except FileNotFoundError:
        return True
    except (OSError, ValueError, StopIteration):
        return False
    return (after['tgid'], after['starttoken']) != (before['tgid'], before['starttoken'])


def group_members(pgid):
    found = []
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal():
            continue
        pid = int(entry.name)
        try:
            # Do not read unrelated processes' protected exe links.
            stat = (entry / 'stat').read_text().rsplit(')', 1)[1].split()
            current_group = int(stat[2])
        except FileNotFoundError:
            continue
        except (OSError, ValueError, IndexError) as error:
            found.append(dict(pid=pid, expected_owned_pgid=pgid,
                              gap='PROCESS_GROUP_SCAN_UNCERTAIN', incomplete=True,
                              error_type=type(error).__name__))
            continue
        if current_group != pgid:
            continue
        try:
            current = identity(pid)
            if current['pgid'] == pgid:
                found.append(current)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, IndexError, StopIteration) as error:
            found.append(dict(pid=pid, expected_owned_pgid=pgid,
                              gap='OWNED_GROUP_IDENTITY_UNCERTAIN', incomplete=True,
                              error_type=type(error).__name__))
    return found


def resources():
    # listdir's own directory handle has closed before counting live FDs.
    names = os.listdir('/proc/self/fd')
    descriptors = []
    for name in names:
        try:
            os.readlink('/proc/self/fd/' + name)
            descriptors.append(int(name))
        except FileNotFoundError:
            continue
    return dict(fd=len(descriptors), tid=len(os.listdir('/proc/self/task')))


def save(path, record):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(record, indent=2) + '\n')
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--commit', required=True)
    parser.add_argument('--build-dir', type=Path, required=True)
    args = parser.parse_args()
    if not args.run:
        parser.error('Explicit --run is required; this launcher does not prepare or build.')
    plan_path = C / 'root-launch-plan.json'
    plan = json.loads(plan_path.read_text())
    if plan.get('approvedRun') is not True or plan.get('status') != 'ROOT_APPROVED_SINGLE_RUN':
        parser.error('Root must bind and approve this one run first.')
    if args.commit != COMMIT or plan.get('sourceCommit') != COMMIT:
        parser.error('Only the reviewed ae4 source commit is permitted.')
    keys = ['actualBuildDir', 'buildEvidenceSHA', 'ELFSHA', 'observerSHA',
            'rootRuntimeReviewPath', 'rootRuntimeReviewSHA']
    if any(not plan.get(key) for key in keys):
        parser.error('NULL future bindings are not executable.')
    build = args.build_dir.resolve(strict=True)
    if str(build) != plan['actualBuildDir'] or build.parent != C:
        parser.error('The exact reviewed private diagnostic build directory is required.')
    if sha(__file__) != plan['rootLaunchSHA'] or sha(C / 'run-with-clock.py') != plan['wrapperSHA']:
        parser.error('Launcher or wrapper source pin changed.')
    if sha(C / 'runtime-plan.json') != plan['observerSHA']:
        parser.error('Observer pin changed.')
    if sha(plan['rootRuntimeReviewPath']) != plan['rootRuntimeReviewSHA']:
        parser.error('Root runtime review pin changed.')
    if sha(build / 'evidence.json') != plan['buildEvidenceSHA']:
        parser.error('Build evidence pin changed.')
    evidence = json.loads((build / 'evidence.json').read_text())
    observer = json.loads((C / 'runtime-plan.json').read_text())
    if evidence['status'] != 'BUILT_NOT_RUN' or evidence['source_commit'] != COMMIT:
        parser.error('Only the actual successful current build is executable.')
    if (evidence['diagnostic_only'] is not True or evidence['formal_SLO'] is not False
            or evidence['actual_current_compile_executions'] != 2
            or evidence['retained_qualified_available'] != 51 or evidence['qualified_available_origins'] != 53
            or evidence['actual_project_link_origins'] != 36 or evidence['helper_recompiled'] is not False
            or evidence['production_archive_or_object_writes'] is not False
            or not evidence['readonly_input_guards_terminal'] or not evidence['forbidden_old_members_not_extracted']):
        parser.error('Only the exact reviewed two-private-TU diagnostic origin closure is executable.')
    if (observer['diagnostic_only'] is not True or observer['formal_slo'] is not False
            or observer['instrumentation_overhead_unmeasured'] is not True
            or observer['approved_run'] is not True
            or observer['state'] != 'ROOT_BOUND_DIAGNOSTIC_RUNTIME_SINGLE_RUN'
            or evidence['plan_sha256'] != observer['approved_plan_sha']
            or sha(C / 'build-plan.json') != evidence['plan_sha256']):
        parser.error('Diagnostic-only runtime and build-plan binding required.')
    if evidence['ELF_sha'] != plan['ELFSHA'] or sha(evidence['ELF']) != plan['ELFSHA']:
        parser.error('Actual ELF pin changed.')
    if (observer['source_commit'] != COMMIT or observer['approved_build_dir'] != str(build)
            or observer['approved_build_evidence_sha'] != plan['buildEvidenceSHA']
            or observer['approved_ELF_sha'] != plan['ELFSHA']):
        parser.error('Observer/build approval bindings disagree.')
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=REPOSITORY, text=True).strip()
    dirty = subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=no'],
                                    cwd=REPOSITORY, text=True)
    if head != COMMIT or dirty:
        parser.error('Current committed tracked source must remain clean and exact.')
    # Never refer to the interactive parent process group as an owned group.
    if os.getsid(0) != os.getpid() or os.getpgrp() != os.getpid():
        os.setsid()  # If the caller is already a group leader, use setsid externally.
    parent = identity(os.getpid())
    if parent['sid'] != parent['pid'] or parent['pgid'] != parent['pid']:
        raise RuntimeError('Launcher did not enter its own session/group')
    name = 'diagnostic-launch-j256-drop-' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
    output = C / (name + '-' + str(os.getpid()))
    output.mkdir(exist_ok=False)
    record_path = output / 'launch.json'
    command = [sys.executable, str(C / 'run-with-clock.py'), '--commit', COMMIT,
               '--build-dir', str(build)]
    record = dict(status='ROOT_PREFLIGHT_COMPLETE', rc=None, argv=sys.argv,
                  diagnostic_only=True, formal_slo=False, instrumentation_overhead_unmeasured=True, ordinary_test_evidence=False,
                  cwd=os.getcwd(), source_commit=COMMIT, build_dir=str(build),
                  build_evidence_sha=plan['buildEvidenceSHA'], ELF_sha=plan['ELFSHA'],
                  observer_sha=plan['observerSHA'], runtime_review_sha=plan['rootRuntimeReviewSHA'],
                  root_launch_plan_sha=sha(plan_path), identity=parent, child_identity=None,
                  child_birth_gone=False, resource_before=None, resource_after=None,
                  resources_balanced=False, wrapper_argv=command, signals=[], exceptions=[],
                  stdout_log=str(output / 'wrapper.stdout.log'), stdout_complete=False)
    save(record_path, record)
    record['resource_before'] = resources()  # No own log or PIPE open at this stage.
    process = None
    try:
        with (output / 'wrapper.stdout.log').open('xb') as log:
            process = subprocess.Popen(command, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, start_new_session=True)
            record['child_identity'] = identity(process.pid)
            record['status'] = 'WRAPPER_RUNNING'
            save(record_path, record)
            assert process.stdout is not None
            while True:
                chunk = process.stdout.readline(65536)
                if not chunk:
                    break
                log.write(chunk)
                # Complete bytes stay in the binary log; forwarding is optional.
                if b'"RUNNING"' in chunk or b'"status": "RUNNING"' in chunk:
                    try:
                        sys.stdout.buffer.write(chunk)
                        sys.stdout.buffer.flush()
                    except BrokenPipeError:
                        pass
            record['rc'] = process.wait()  # No added timeout or business signal.
            process.stdout.close()
            record['stdout_complete'] = True
        # Both the PIPE and log are now closed, matching the before stage.
        record['resource_after'] = resources()
        record['resources_balanced'] = record['resource_before'] == record['resource_after']
        record['child_birth_gone'] = birth_gone(record['child_identity'])
        record['child_group_members_after'] = group_members(record['child_identity']['pgid'])
        record['status'] = 'WRAPPER_TERMINAL_INSPECT_NATIVE_EVIDENCE'
        save(record_path, record)
        print(json.dumps({'status': record['status'], 'record': str(record_path), 'rc': record['rc']}), flush=True)
        return 0 if (record['rc'] == 0 and record['resources_balanced']
                     and record['child_birth_gone'] and not record['child_group_members_after']) else 1
    except BaseException as error:
        # Preserve actual incomplete state. No kill, retry, timeout, or claim of closure.
        record['status'] = 'ROOT_LAUNCH_EXCEPTION_INSPECT_OWNED_CHILD'
        record['exceptions'].append({'type': type(error).__name__, 'message': str(error)})
        if process is not None:
            record['observed_child_rc'] = process.poll()
            record['child_birth_gone'] = birth_gone(record['child_identity'])
        save(record_path, record)
        raise


if __name__ == '__main__':
    raise SystemExit(main())

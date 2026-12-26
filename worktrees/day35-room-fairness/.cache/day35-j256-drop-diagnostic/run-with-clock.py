#!/usr/bin/env python3
"""Diagnostic-only clock wrapper; original workload/guards unchanged; overhead unmeasured, never SLO."""
from pathlib import Path
import argparse, datetime, hashlib, json, os, subprocess, sys
C = Path(__file__).resolve().parent
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
def identity(pid, role):
    try:
        d = Path('/proc', str(pid))
        stat = (d / 'stat').read_text().rsplit(')', 1)[1].split()
        status = (d / 'status').read_text().splitlines()
        tgid = int(next(v.split()[1] for v in status if v.startswith('Tgid:')))
        return {'pid': pid, 'tgid': tgid, 'starttoken': int(stat[19]), 'pgid': int(stat[2]),
                'exe': str((d / 'exe').resolve()), 'role': role}
    except (OSError, ValueError, StopIteration):
        return None

def gone(old):
    if not old:
        return False
    now = identity(old['pid'], old['role'])
    return not now or (now['tgid'], now['starttoken']) != (old['tgid'], old['starttoken'])

def group_gone(pgid):
    try:
        os.killpg(pgid, 0)
        return False
    except ProcessLookupError:
        return True

a = argparse.ArgumentParser()
a.add_argument('--commit', required=True)
a.add_argument('--build-dir', type=Path, required=True)
args = a.parse_args()
observer = json.loads((C / 'runtime-plan.json').read_text())
plan = json.loads((C / 'build-plan.json').read_text())
build = args.build_dir.resolve()
e = json.loads((build / 'evidence.json').read_text())
assert args.commit == observer['source_commit'] == e['source_commit']
assert observer.get('approved_build_dir') and observer.get('approved_build_evidence_sha') and observer.get('approved_ELF_sha'), 'Root build binding required before RUN'
assert str(build) == observer['approved_build_dir']
assert sha(build / 'evidence.json') == observer['approved_build_evidence_sha']
assert e['ELF_sha'] == observer['approved_ELF_sha']
assert e['plan_sha256'] == sha(C / 'build-plan.json') == observer['approved_plan_sha']
assert e['status'] == 'BUILT_NOT_RUN' and e['diagnostic_only'] is True and e['formal_SLO'] is False and e['source_stable']
assert e['actual_current_compile_executions'] == 2 and e['retained_qualified_available'] == 51 and e['qualified_available_origins'] == 53
assert e['actual_project_link_origins'] == e['complete_linked_TUs'] == 36 and e['retained_actual_project_origins'] == 34
assert e['helper_recompiled'] is False and e['production_archive_or_object_writes'] is False and e['all23archives_readonly'] is True
assert e['forbidden_old_members_not_extracted'] and e['readonly_input_guards_terminal'] and e['source_and_baseline_stable']
assert e['parent_resources_stable'] and not e['all_owned_groups_remaining'] and not e['business_run']
assert e['objects'][plan['baseline_helper']] == plan['baseline_helper_sha256']
assert any(row['object'] == plan['baseline_helper'] and row['fresh_in_this_invocation'] is False for row in e['compile_rows'])
assert observer['diagnostic_only'] is True and observer['instrumentation_overhead_unmeasured'] is True and observer['formal_slo'] is False
assert observer['approved_run'] is True and observer['state'] == 'ROOT_BOUND_DIAGNOSTIC_RUNTIME_SINGLE_RUN'
for path, expected in observer['prepared_files'].items():
    assert sha(path) == expected, path
assert sha(C / 'clock-sidecar.py') == '43aaf10e8f10e3864d5e6fc35c7768dc9f8d6ec36f70dcaabcd8029ae76ddc80'
run = C / ('clock-launch-j256-drop-diagnostic-' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'))
run.mkdir()
record = {'status': 'OBSERVER_PREFLIGHT', 'source_commit': args.commit, 'build': str(build),
          'formal_slo': False, 'diagnostic_only': True, 'ordinary_test_evidence': False, 'extra_clock_instrumentation': True, 'instrumentation_overhead_unmeasured': True,
          'observer_plan_sha': sha(C / 'runtime-plan.json'), 'wrapper_source_sha': sha(__file__),
          'sidecar_source_sha': sha(C / 'clock-sidecar.py'), 'owned': [], 'observer_gaps': [],
          'scope': 'Single native component TGID plus supervisor and optional read-only clock observer. No perf or fault injection.'}
def save():
    (run / 'evidence.json').write_text(json.dumps(record, indent=2) + '\n')
argv = [sys.executable, str(C / 'supervise.py'), '--commit', args.commit, '--profile', 'formal', '--build-dir', str(build)]
clock, clocklog = None, None
with (run / 'supervisor-output.log').open('w') as log:
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, start_new_session=True)
    record.update(status='SUPERVISOR_RUNNING', argv=argv)
    owner = identity(proc.pid, 'component_supervisor')
    record['owned'].append(owner)
    save()
    for line in proc.stdout:
        log.write(line)
        log.flush()
        print(line, end='', flush=True)
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if message.get('status') == 'RUNNING':
            assert clock is None, 'Never start a second sidecar'
            pid = message['pid']
            native = identity(pid, 'native_owned_by_this_supervisor')
            assert native and native['pid'] == native['tgid'] == message['tgid']
            assert native['starttoken'] == message['starttoken'] and native['exe'] == message['exe'] == e['ELF']
            record['owned'].append(native)
            sideargv = [sys.executable, str(C / 'clock-sidecar.py'), '--pid', str(pid),
                        '--starttoken', str(native['starttoken']), '--out', str(run / 'timex.csv'),
                        '--max-seconds', '310', '--interval', '0.5']
            clocklog = (run / 'sidecar-output.log').open('w')
            clock = subprocess.Popen(sideargv, stdout=clocklog, stderr=subprocess.STDOUT, start_new_session=True)
            record['owned'].append(identity(clock.pid, 'mode0_clock_observer'))
            record.update(sidecar_argv=sideargv, supervised_out=message['out'])
            save()
    record['supervisor_rc'] = proc.wait()
if clock:
    try:
        record['sidecar_rc'] = clock.wait(timeout=50)
    except subprocess.TimeoutExpired:
        record['observer_gaps'].append('sidecar_wait_timeout_residual_requires_root_handling')
    finally:
        clocklog.close()
else:
    record['observer_gaps'].append('no_running_native_identity_no_sidecar_started')
record['final_owned_gone'] = [bool(x and gone(x) and group_gone(x['pgid'])) for x in record['owned']]
record['all_owned_gone'] = bool(record['owned']) and all(record['final_owned_gone'])
if not record['all_owned_gone']:
    record['observer_gaps'].append('owned_observer_or_component_identity_residual_requires_root_handling')
record['observer_plan_stable'] = sha(C / 'runtime-plan.json') == record['observer_plan_sha']
record['status'] = 'COMPONENT_DIAGNOSTIC_TERMINAL_ORIGINAL_GATES_PRESERVED' if record['all_owned_gone'] and not record['observer_gaps'] else 'OBSERVER_GAP_PRESERVED'
save()
print(json.dumps({'wrapper_evidence': str(run / 'evidence.json'), 'supervisor_rc': record['supervisor_rc'],
                  'sidecar_rc': record.get('sidecar_rc'), 'all_owned_gone': record['all_owned_gone'],
                  'observer_gaps': record['observer_gaps']}), flush=True)
raise SystemExit(record['supervisor_rc'] or record.get('sidecar_rc', 1) or (1 if record['observer_gaps'] else 0))

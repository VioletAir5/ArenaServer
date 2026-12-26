#!/usr/bin/env python3
"""Supervise only the approved single-PID C++ component helper, without fault injection."""
from pathlib import Path
import argparse, csv, datetime, hashlib, json, os, signal, subprocess, time, traceback
R = Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
C = Path(__file__).resolve().parent
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
a = argparse.ArgumentParser()
a.add_argument('--commit', required=True)
a.add_argument('--build-dir', type=Path, required=True)
a.add_argument('--profile', choices=['formal'], default='formal')
args = a.parse_args()
observer_path = C / 'observer-plan.json'
observer = json.loads(observer_path.read_text())
plan = json.loads((C / 'build-plan.json').read_text())
build_dir = args.build_dir.resolve()
built = json.loads((build_dir / 'evidence.json').read_text())
elf = Path(built['ELF']).resolve()
O = C / ('supervised-formal-v27-' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'))
O.mkdir()
E = {'status': 'PREFLIGHT', 'source_commit': args.commit, 'formal_slo': False, 'forced': False,
     'guard_seconds': 300, 'profile': 'formal', 'build': str(build_dir),
     'supervisor_version': 'v27-current-header-affected-rebuild-single-component', 'signals_sent': [],
     'component_scope': 'One C++ helper TGID, 1000normal+1hot,2002sessions; two RoomWorker objects in that same PID. No production multiprocess service runner, database or fault injection.'}
P = None
identity = None
leaders, threads = {}, {}
tracked = {**plan['protected_inputs'], **built['source_pins'], **built['dependencies'], **built['LOAD_SHA'], **built['DSOs']}
tracked.update(observer['prepared_files'])
tracked[str(C / 'build-plan.json')] = built['plan_sha256']
tracked[str(observer_path)] = sha(observer_path)
tracked[str(build_dir / 'evidence.json')] = sha(build_dir / 'evidence.json')
tracked[str(elf)] = built['ELF_sha']
def save():
    (O / 'evidence.json').write_text(json.dumps(E, indent=2) + '\n')
def hash_snapshot():
    actual = {}
    for path in tracked:
        try:
            actual[path] = sha(path)
        except OSError:
            actual[path] = None
    return actual

def stable(phase):
    assert args.commit == plan['source_commit'] == observer['source_commit']
    assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=R, text=True).strip() == args.commit
    assert not subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=no'], cwd=R, text=True).strip()
    actual = hash_snapshot()
    E['actual_hashes_' + phase] = actual
    assert actual == tracked, 'Source/ELF/archive/DSO/dependency hash drift'
    assert not any(os.environ.get(k) for k in ['LD_PRELOAD', 'LD_AUDIT', 'ARENA_CLOCKSHIM', 'CLOCKSHIM'])
def info(pid):
    try:
        d = Path('/proc', str(pid))
        status = (d / 'status').read_text().splitlines()
        tgid = int(next(x.split()[1] for x in status if x.startswith('Tgid:')))
        stat = (d / 'stat').read_text().rsplit(')', 1)[1].split()
        return {'pid': pid, 'tgid': tgid, 'pgid': int(stat[2]), 'sid': int(stat[3]),
                'starttoken': int(stat[19]), 'exe': str((d / 'exe').resolve())}
    except (OSError, ValueError, StopIteration):
        return None
def gone(old):
    now = info(old['pid'])
    return now is None or (now['starttoken'], now['tgid']) != (old['starttoken'], old['tgid'])
def group_members(pgid):
    result = []
    for d in Path('/proc').iterdir():
        if not d.name.isdigit():
            continue
        try:
            stat = (d / 'stat').read_text().rsplit(')', 1)[1].split()
            if int(stat[2]) == pgid:
                x = info(int(d.name))
                if x:
                    result.append(x)
        except (OSError, ValueError):
            pass
    return result

def observe(pid):
    todo, visited = [pid], set()
    while todo:
        n = todo.pop()
        if n in visited:
            continue
        visited.add(n)
        x = info(n)
        if not x:
            continue
        if x['pid'] != x['tgid']:
            threads[(x['tgid'], n, x['starttoken'])] = x
            continue
        leaders[(n, x['starttoken'])] = x
        try:
            tasks = list(Path('/proc', str(n), 'task').iterdir())
        except OSError:
            continue
        for task in tasks:
            z = info(int(task.name))
            if z:
                threads[(z['tgid'], z['pid'], z['starttoken'])] = z
            try:
                todo.extend(int(v) for v in (task / 'children').read_text().split())
            except OSError:
                pass

def terminate_owned(reason):
    # Exactly one attempt, and only while the original process leader
    # still proves ownership of its dedicated test process group.
    if P is None or E['signals_sent']:
        return
    now = info(P.pid)
    if identity and now == identity and now['pgid'] == now['sid'] == P.pid:
        E['forced'] = True
        try:
            os.killpg(P.pid, signal.SIGTERM)
            E['signals_sent'].append({'signal': 'SIGTERM', 'reason': reason, 'identity': now})
        except ProcessLookupError:
            pass
    else:
        E['termination_identity_gap'] = reason

def parse_fields(line):
    result = {}
    for item in line.split()[1:]:
        if '=' in item:
            k, v = item.split('=', 1)
            result[k] = int(v) if v.isdigit() else v
    return result

def records(path, prefixes):
    result = {p: [] for p in prefixes}
    # Full raw files remain on disk. Stream only selected marker lines;
    # never truncate either native stdout or the trace stderr footer.
    with path.open('r', errors='replace') as source:
        for line in source:
            for prefix in prefixes:
                if line.startswith(prefix):
                    if prefix == 'D35_JOURNAL ':
                        raw = line.rstrip('\r\n')
                        parts = raw.split(maxsplit=8)
                        names = ['journal_id', 'api_address', 'state_address', 'closed',
                                 'conflicts', 'rejected', 'io_failures']
                        if len(parts) == 9 and all(v.isdigit() for v in parts[1:8]) and int(parts[4]) in [0, 1]:
                            item = dict(zip(names, map(int, parts[1:8])))
                            item.update(directory=parts[8], raw=raw, schema=1)
                        else:
                            item = {'raw': raw, 'schema_error': 'Expected marker + seven unsigned numbers + directory'}
                        result[prefix].append(item)
                    else:
                        result[prefix].append(parse_fields(line))
                    break
    return result

def one(rows, prefix):
    return rows[prefix][0] if len(rows[prefix]) == 1 else None

def collect_identity_end():
    E['observed_processes'] = list(leaders.values())
    E['observed_threads'] = list(threads.values())
    E['all_processes_gone'] = bool(identity) and all(gone(x) for x in leaders.values())
    E['all_threads_gone'] = bool(identity) and all(gone(x) for x in threads.values())
    residual = group_members(P.pid) if P else []
    E['group_gone'] = P is not None and not residual
    E['residual_processes'] = residual
    E['identity_scope_limit'] = 'Observed TGID/TID birth identities plus dedicated group absence. This is not a whole-machine leak proof; same-TGID worker threads are not extra worker processes.'

try:
    assert built['status'] == 'BUILT_NOT_RUN' and built['source_commit'] == args.commit
    counts = plan['expected_counts']
    assert built['expected_counts'] == counts and built['actual_current_compile_executions'] == counts['fresh_total']
    assert built['qualified_available_origins'] == 53 and built['retained_qualified_available'] == counts['retained_available']
    assert built['actual_project_link_origins'] == 36 and len(built['selected_project_archive_members']) == counts['retained_AR_members'] and built['forbidden_old_members_not_extracted']
    assert built['current_linked_TU_count'] == counts['fresh_linked'] and built['unlinked_current_production_TU_count'] == counts['fresh_unlinked_production']
    assert built['helper_recompiled'] and built['current_new_helper_TU_count'] == counts['fresh_helper'] == 1
    assert len(built['MMD_proofs']) == counts['fresh_total'] and all(plan['dependency_rebuild_delta']['observed_header'] in proof['actual_dependencies'] for proof in built['MMD_proofs'].values())
    assert built['source_stable'] and not built['business_run'] and not built['forced']
    assert built['all23archives_readonly'] and not built['protected_archive_or_object_writes'] and not built['diagnostic_only']
    assert sha(C / 'build-plan.json') == built['plan_sha256']
    # Root must bind the real successful build and one future run.
    assert observer['state'] == 'ROOT_APPROVED_SINGLE_CURRENT_HEADER_FORMAL_RUN' and observer['approved_run'] is True
    assert plan['normal_commit_binding']['commit'] == args.commit and plan['normal_commit_binding']['ordinary_unique_current'] == 193
    assert observer.get('approved_build_dir') and observer.get('approved_build_evidence_sha') and observer.get('approved_ELF_sha'), 'Root build binding required before RUN'
    assert str(build_dir) == observer['approved_build_dir']
    assert sha(build_dir / 'evidence.json') == observer['approved_build_evidence_sha']
    assert built['ELF_sha'] == observer['approved_ELF_sha']
    E['actual_build_evidence_sha'] = sha(build_dir / 'evidence.json')
    E['actual_ELF_sha'] = built['ELF_sha']
    stable('before')
    E['tracked_hashes_before'] = tracked
    E['fd_before'] = len(list(Path('/proc/self/fd').iterdir()))
    E['threads_before'] = len(list(Path('/proc/self/task').iterdir()))
    state = O / 'state'
    state.mkdir()
    argv = [str(elf), str(state), '--formal']
    E['argv'] = argv
    with (O / 'native.log').open('wb') as log, (O / 'trace.stderr.log').open('wb') as trace, (O / 'clocks.csv').open('w', newline='') as clocks:
        w = csv.writer(clocks)
        w.writerow(['mono_before_ns', 'realtime_ns', 'raw_ns', 'mono_after_ns'])
        P = subprocess.Popen(argv, cwd=R, stdout=log, stderr=trace, start_new_session=True)
        identity = info(P.pid)
        assert identity and identity['pid'] == identity['tgid'] == P.pid
        assert identity['pgid'] == identity['sid'] == P.pid and identity['exe'] == str(elf)
        observe(P.pid)
        E.update(status='RUNNING', popen_pid=P.pid, native_identity=identity)
        save()
        print(json.dumps({'status': 'RUNNING', 'pid': P.pid, 'tgid': identity['tgid'],
                          'starttoken': identity['starttoken'], 'exe': identity['exe'], 'out': str(O)}), flush=True)
        end, nextscan = time.monotonic() + 300, 0
        while P.poll() is None:
            m0 = time.monotonic_ns()
            rt = time.time_ns()
            raw = time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
            m1 = time.monotonic_ns()
            w.writerow([m0, rt, raw, m1])
            if time.monotonic() >= nextscan:
                observe(P.pid)
                nextscan = time.monotonic() + .1
            if time.monotonic() >= end:
                terminate_owned('original300s_guard')
                break
            time.sleep(.01)
        try:
            E['native_exit'] = P.wait(timeout=5)
        except subprocess.TimeoutExpired:
            E['forced'] = True
            E['native_exit'] = None
            E['residual_requires_root_handling'] = True
    collect_identity_end()
    assert E['native_exit'] is not None, 'Owned test process did not exit after bounded wait; residual requires Root handling'
    assert list(leaders.values()) == [identity], 'Unexpected extra component process'
    rows = records(O / 'native.log', ['BRIDGE_RESULT ', 'COHORT_CAPTURE ', 'AUTOMATIC_INSTANCE ', 'HOT_FINAL ', 'HOT_CAPTURE ', 'HOT_FINAL_ERROR ', 'COMPONENT_OWNER_FINAL ', 'COMPONENT_WORKER_FINAL ', 'SCOPE '])
    result, capture, auto = one(rows, 'BRIDGE_RESULT '), one(rows, 'COHORT_CAPTURE '), one(rows, 'AUTOMATIC_INSTANCE ')
    hot, hot_capture = one(rows, 'HOT_FINAL '), one(rows, 'HOT_CAPTURE ')
    E.update(result=result, capture=capture, automatic_instance=auto, hot_final=hot, hot_capture=hot_capture,
             hot_final_errors=rows['HOT_FINAL_ERROR '], component_owner_finals=rows['COMPONENT_OWNER_FINAL '],
             component_worker_finals=rows['COMPONENT_WORKER_FINAL '], actual_scope=one(rows, 'SCOPE '))
    profile = observer['profiles']['formal']
    target = profile['actual_api_offer_target']
    # These original observation and success gates are copied from v5;
    # new component/trace counters do not redefine business outcomes.
    hot_ok = bool(hot and hot_capture and hot.get('offered') == hot.get('confirmed_in_window') == target and
        all(hot.get(k) == 0 for k in ['gap', 'unresolved', 'generator_missed', 'unknown', 'boundary_unknown', 'outside_window']) and
        hot.get('applied', 0) > 0 and hot.get('wal_admitted', 0) > 0 and
        all(hot_capture.get(k) == 0 for k in ['duplicate', 'stale', 'conflict', 'not_member', 'invalid', 'worker_overload', 'domain_reject', 'malformed_receipt', 'unknown_receipts', 'audit_overflow']))
    E['hot_observation_gate'] = hot_ok
    stable('after')
    E['stable'] = True
    E['tracked_hashes_after'] = tracked
    E['fd_after'] = len(list(Path('/proc/self/fd').iterdir()))
    E['threads_after'] = len(list(Path('/proc/self/task').iterdir()))
    physical = bool(result and result.get('physical_closed') == 1 and result.get('fd_before') == result.get('fd_after') and result.get('threads_before') == result.get('threads_after'))
    E['native_physical_close_proven'] = physical
    with (O / 'native.log').open('r', errors='replace') as log:
        E['ungraceful_close'] = any(line.startswith('CLOSE_FAILURE') for line in log)
    success = (hot_ok and E['native_exit'] == 0 and not E['forced'] and physical and result.get('accepted') == 1 and
        result.get('expected') == result.get('seen') == result.get('sample_count') == profile['normal_due'] and
        result.get('missing') == result.get('collector_errors') == result.get('observer_failures') == 0 and
        result.get('callback_total') == result.get('auto_applied') and capture and capture.get('end_reached') == 1 and
        auto and auto.get('worker_uuid_preserved') == 1 and
        auto['T0_ns'] - auto['warm_start_ns'] == 10000000000 and auto['T1_ns'] - auto['T0_ns'] == profile['measure_seconds'] * 1000000000 and
        E['all_processes_gone'] and E['all_threads_gone'] and E['group_gone'] and
        E['fd_before'] == E['fd_after'] and E['threads_before'] == E['threads_after'])
    E['native_original_gates_met'] = bool(success)
    E['status'] = 'FORMAL_CANDIDATE_REQUIRES_AUDIT' if success else 'HOT_WORKLOAD_GAP_PRESERVED'
    E['formal_remaining'] = observer['formal_remaining']
except Exception as error:
    E.update(status='SUPERVISOR_OR_NATIVE_GAP_PRESERVED', error=repr(error))
    (O / 'error.log').write_text(traceback.format_exc())
finally:
    if P and P.poll() is None:
        terminate_owned('exception_cleanup')
        try:
            E['native_exit'] = P.wait(timeout=5)
        except subprocess.TimeoutExpired:
            E['residual_requires_root_handling'] = True
    if P:
        collect_identity_end()
    if 'actual_hashes_after' not in E:
        E['actual_hashes_after'] = hash_snapshot()
    E['hashes_stable_before_after'] = E.get('actual_hashes_before') == E.get('actual_hashes_after') == tracked
    E['raw_files_may_still_grow'] = bool(P and P.poll() is None)
    # Ordinary uninstrumented current Release: cold private diagnostics
    # are intentionally unavailable, never a false diagnostic failure.
    E['co_attribution_available'] = False
    E['co_attribution_instances'] = None
    E['co_attribution_conservation'] = None
    E['trace_diagnostic_complete'] = None
    E['cold_diagnostics_status'] = 'NOT_AVAILABLE_UNINSTRUMENTED_V27'
    E['worker_journal_conflicts_available'] = False
    E['trace_journals'] = None
    E['trace_completeness_is_separate_from_original_native_gates'] = True
    E['raw_files'] = {name: {'bytes': (O / name).stat().st_size, 'sha256': sha(O / name)} for name in ['native.log', 'trace.stderr.log', 'clocks.csv'] if (O / name).exists()}
    save()
    print(json.dumps({'status': E['status'], 'out': str(O), 'native_exit': E.get('native_exit'),
                      'forced': E['forced'], 'residual': E.get('residual_processes', []), 'error': E.get('error')}), flush=True)
raise SystemExit(0 if E['status'] == 'FORMAL_CANDIDATE_REQUIRES_AUDIT' else 1)

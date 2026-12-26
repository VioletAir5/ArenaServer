#!/usr/bin/env python3
"""Offline finalized-input diagnostic parser. No SLO or phase inference.
Prepared source only; invoke only after the caller has sealed both inputs.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re

STATUS = ['OK', 'INVALID_ARGUMENT', 'NOT_FOUND', 'UNAVAILABLE',
          'OVERLOADED', 'DEADLINE_EXCEEDED', 'CANCELLED', 'CONFLICT',
          'INTERNAL', 'OUTCOME_UNKNOWN', 'UNAUTHENTICATED',
          'INCOMPATIBLE_VERSION', 'CALL_CYCLE', 'unknown']
AH = ['accepted_or_success', 'Cancelled', 'Capacity', 'Unavailable',
      'OutcomeUnknown', 'InvalidState', 'unknown']
METHOD = ['ExecuteReply', 'otherControlReply', 'HealthReply']
KIND = ['TypedRoomBuilder', 'GenericMutation']
STAGE = ['rpc_serial_exhausted', 'rpc_start_exception',
         'rpc_owner_handler_exception_after_done',
         'enqueue_stopping_after_complete', 'data_action_queue_full',
         'control_action_queue_full', 'flush_no_fitting_front_after_complete',
         'proposal_image_or_resultcount_invalid',
         'replay_tick_or_previous_image_decode_invalid', 'replay_encode_invalid',
         'action_capture_expansion_over_credit', 'failedDoneObservedStopping',
         'AH_submit_bad_alloc_exception', 'AH_submit_other_exception',
         'execute_operation_count_overlimit', 'reserved_zero']
REASONS = ['messageBudget', 'globalJobs', 'controlJobs', 'dataJobs',
           'perRoomJobs', 'perRoomBytes', 'perRoomOps', 'globalBytes',
           'globalOps', 'unknown']
RPC = ['CLAIMED_INCLUDING_SYNTHETIC', 'SYNCHRONOUS_RPC_REFUSED',
       'OWNER_DELIVERED']
SHAPES = {**{x: 42 for x in RPC}, 'AH_ADMISSION': 14, 'AH_COMPLETION': 14,
          'DRAINED_ACTIONS': 6, 'DONE_SUCCESS_FAILED': 2, 'STAGES': 16,
          'BATCH_ACTIONS_HISTOGRAM': 24, 'BATCH_TOTALS': 8, 'BATCH_MAXIMA': 4}
KV = re.compile(r'([A-Za-z_][A-Za-z_0-9]*)=([^\s]+)')
MAX_BYTES, MAX_LINE = 64 * 1024 * 1024, 65536

def fields(text):
    result = {}
    for key, value in KV.findall(text):
        if key in result:
            raise ValueError('duplicate key: ' + key)
        result[key] = int(value) if re.fullmatch(r'[0-9]+', value) else value
    return result

def finalized_lines(path, expected):
    before = path.stat()
    if before.st_size > MAX_BYTES:
        raise ValueError('input exceeds 64MiB bound: ' + str(path))
    digest, rows, total = hashlib.sha256(), [], 0
    with path.open('rb') as stream:
        for number, data in enumerate(iter(lambda: stream.readline(MAX_LINE + 1), b''), 1):
            total += len(data)
            if len(data) > MAX_LINE or total > MAX_BYTES:
                raise ValueError('input line/byte bound exceeded')
            digest.update(data)
            # Retain only bounded marker lines, never business payload text.
            text = data.decode('utf-8', errors='strict').strip()
            if text.startswith(('CO_DROP_DIAG_', 'DAY35_WORKER_DROP_REASONS ',
                                'COMPONENT_OWNER_FINAL ', 'COMPONENT_WORKER_FINAL ',
                                'CAPACITY_CONFIG ', 'AUTOMATIC_INSTANCE ', 'BRIDGE_ERROR ')):
                rows.append((number, text))
                if len(rows) > 2048:
                    raise ValueError('diagnostic marker bound exceeded')
    after = path.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise ValueError('input changed while reading: ' + str(path))
    sha = digest.hexdigest()
    if expected and sha != expected:
        raise ValueError('input SHA256 mismatch: ' + str(path))
    return rows, {'path': str(path), 'sha256': sha, 'bytes': total}

def matrix(values, row_names, columns):
    width = len(columns)
    return {name: dict(zip(columns, values[i * width:(i + 1) * width]))
            for i, name in enumerate(row_names)}

def parse(stderr_rows, native_rows):
    gaps, checks, blocks, workers = [], [], [], []
    current = None
    for line, text in stderr_rows:
        if text.startswith('CO_DROP_DIAG_BEGIN '):
            if current is not None:
                gaps.append('nested/missing Co END before stderr line ' + str(line))
                blocks.append(current)
            current = {'line': line, 'header': fields(text), 'rows': {}, 'ended': False}
        elif text == 'CO_DROP_DIAG_END':
            if current is None:
                gaps.append('orphan Co END at stderr line ' + str(line))
            else:
                current['ended'] = True
                blocks.append(current)
                current = None
        elif text.startswith('CO_DROP_DIAG_'):
            label, separator, csv = text[len('CO_DROP_DIAG_'):].partition(' values=')
            if current is None or label not in SHAPES or not separator or label in current['rows']:
                gaps.append('malformed/orphan/duplicate Co table at stderr line ' + str(line))
                continue
            if not re.fullmatch(r'[0-9]+(?:,[0-9]+)*', csv):
                gaps.append('noninteger Co table at stderr line ' + str(line))
                continue
            current['rows'][label] = [int(x) for x in csv.split(',')]
        elif text.startswith('DAY35_WORKER_DROP_REASONS '):
            workers.append({'line': line, **fields(text)})
    if current is not None:
        gaps.append('unterminated Co block')
        blocks.append(current)
    if len(blocks) > 64 or len(workers) > 16:
        raise ValueError('component lifetime bound exceeded')
    owners, finals, capacities, automatic, errors = [], [], [], [], []
    for line, text in native_rows:
        item = {'line': line, **fields(text)}
        if text.startswith('COMPONENT_OWNER_FINAL '): owners.append(item)
        elif text.startswith('COMPONENT_WORKER_FINAL '): finals.append(item)
        elif text.startswith('CAPACITY_CONFIG '): capacities.append(item)
        elif text.startswith('AUTOMATIC_INSTANCE '): automatic.append(item)
        elif text.startswith('BRIDGE_ERROR '): errors.append({'line': line, 'message': text[len('BRIDGE_ERROR '):]})
    if not blocks: gaps.append('no Co lifetime dump')
    reports = []
    for index, block in enumerate(blocks, 1):
        name, header, rows = 'Co#' + str(index), block['header'], block['rows']
        report = {'instance': name, 'scope': 'whole_instance_not_phase', **block}
        reports.append(report)
        valid = block['ended'] and all(len(rows.get(k, [])) == n for k, n in SHAPES.items())
        for field in ['birth_mono_ns', 'end_mono_ns', 'I', 'B', 'rejected', 'closed_observed', 'stopped']:
            valid = valid and isinstance(header.get(field), int)
        if not valid:
            gaps.append(name + ': incomplete/malformed diagnostic block')
            continue
        if header['closed_observed'] != 1 or header['stopped'] != 1:
            gaps.append(name + ': closed flag not proven')
        checks.append({'scope': name, 'check': 'done.failed_equals_original_rejected',
                       'pass': rows['DONE_SUCCESS_FAILED'][1] == header['rejected']})
        checks.append({'scope': name, 'check': 'stage11_observed_stopping_is_subset_of_done_failed',
                       'pass': rows['STAGES'][11] <= rows['DONE_SUCCESS_FAILED'][1]})
        report['decoded'] = {x: matrix(rows[x], METHOD, STATUS) for x in RPC}
        report['decoded'].update({x: matrix(rows[x], KIND, AH) for x in ['AH_ADMISSION', 'AH_COMPLETION']})
        report['decoded']['DRAINED_ACTIONS'] = matrix(rows['DRAINED_ACTIONS'], KIND,
            ['AHcommitted_and_accepted', 'AHcommitted_but_action_guardfalse', 'AHfailed'])
        report['decoded']['DONE_SUCCESS_FAILED'] = dict(zip(['success', 'failed'], rows['DONE_SUCCESS_FAILED']))
        report['decoded']['STAGES'] = dict(zip(STAGE, rows['STAGES']))
        report['batch_checks'] = []
        for kind, kind_name in enumerate(KIND):
            hist = rows['BATCH_ACTIONS_HISTOGRAM'][kind * 12:(kind + 1) * 12]
            attempts, actions, commands, declared_bytes = rows['BATCH_TOTALS'][kind * 4:(kind + 1) * 4]
            maximum, byte_max = rows['BATCH_MAXIMA'][kind * 2:(kind + 1) * 2]
            low = [1, 2, 3, 5, 9, 17, 33, 65, 129, 257, 513, 1025]
            high = [1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, maximum]
            nonempty = [i for i, count in enumerate(hist) if count]
            consistent = (sum(hist) == attempts and sum(a * b for a, b in zip(low, hist)) <= actions
                          and actions <= sum(a * b for a, b in zip(high, hist))
                          and ((attempts == 0 and actions == maximum == 0) or
                               (attempts > 0 and maximum <= actions <= attempts * maximum
                                and low[nonempty[-1]] <= maximum <= high[nonempty[-1]])))
            check = {'scope': name, 'kind': kind_name, 'check': 'batch_histogram_attempt_and_action_bounds', 'pass': consistent}
            checks.append(check)
            report['batch_checks'].append({**check, 'histogram': hist, 'attempts': attempts,
                'actions_sum': actions, 'actions_max': maximum,
                'declared_commands_sum': commands if kind == 0 else None,
                'declared_bytes_sum': declared_bytes if kind == 0 else None,
                'declared_bytes_max': byte_max if kind == 0 else None,
                'generic_declared_bytes_and_commands': 'unavailable' if kind else 'not_generic'})
        candidates = []
        for owner_index, owner in enumerate(owners):
            generation = owner.get('owner_generation')
            caps = [c for c in capacities if c.get('owner_generation') == generation]
            if (owner.get('coordinator_present') == 1 and
                isinstance(owner.get('mono_ns'), int) and
                header['birth_mono_ns'] <= owner['mono_ns'] <= header['end_mono_ns'] and
                owner.get('coordinator_rejected') == header['rejected'] and len(caps) == 1 and
                caps[0].get('coordinator_inflight_model') == header['I'] and
                caps[0].get('coordinator_batch_model') == header['B']):
                candidates.append(owner_index)
        report['owner_final_candidates'] = candidates
    for report in reports:
        candidates = report.get('owner_final_candidates', [])
        unique = len(candidates) == 1 and sum(candidates[0] in r.get('owner_final_candidates', []) for r in reports) == 1
        report['owner_generation'] = owners[candidates[0]].get('owner_generation') if unique else None
        report['owner_correlation'] = 'unique_birth_end_rejected_I_B_match' if unique else 'missing_or_ambiguous'
        if not unique: gaps.append(report['instance'] + ': owner generation not uniquely correlated')
    for owner_index, owner in enumerate(owners):
        if owner.get('coordinator_present') == 1 and sum(
            r.get('owner_correlation') == 'unique_birth_end_rejected_I_B_match' and
            r.get('owner_final_candidates') == [owner_index] for r in reports) != 1:
            gaps.append('OWNER_FINAL lacks one matching Co lifetime at line ' + str(owner['line']))
    terminal = None
    if finals and all(isinstance(f.get('mono_ns'), int) for f in finals):
        latest = max(f['mono_ns'] for f in finals)
        terminal_candidates = [f for f in finals if f['mono_ns'] == latest]
        if len(terminal_candidates) == 1: terminal = terminal_candidates[0]
    if terminal is None: gaps.append('no unique terminal COMPONENT_WORKER_FINAL')
    worker_reports = []
    for node, column in [('room-a', 'a'), ('room-b', 'b')]:
        observed = [w for w in workers if w.get('node') == node]
        item = {'node': node, 'scope': 'wholeWorkerLifetime', 'rows': observed,
                'terminal_snapshot': terminal, 'unknown': observed[0].get('unknown') if len(observed) == 1 else None}
        worker_reports.append(item)
        complete = len(observed) == 1 and all(isinstance(observed[0].get(k), int) for k in REASONS + ['counterDropped', 'sumReasons'])
        if not complete or observed[0].get('closed') != 1 or observed[0].get('wholeWorkerLifetime') != 1:
            gaps.append(node + ': missing/duplicate/malformed/unclosed whole-lifetime row')
            continue
        row = observed[0]
        checks.append({'scope': node, 'check': 'dropped_equals_sum_of_ten_exclusive_reasons',
                       'pass': row['counterDropped'] == row['sumReasons'] == sum(row[k] for k in REASONS)})
        if terminal is not None and terminal.get('worker_' + column + '_present') == 1:
            checks.append({'scope': node, 'check': 'dropped_equals_terminal_component_snapshot',
                           'pass': row['counterDropped'] == terminal.get('worker_' + column + '_dropped')})
        else: gaps.append(node + ': terminal presence not proven')
    if any(w.get('node') not in ['room-a', 'room-b'] for w in workers):
        gaps.append('unexpected Worker node; no forced mapping or summation')
    return {'schema_version': 1, 'diagnostic_only_not_SLO_evidence': True,
        'coverage_complete': not gaps, 'counter_checks_passed': all(c['pass'] for c in checks) if checks else False,
        'coverage_gaps': gaps, 'checks': checks, 'co_lifetimes': reports, 'worker_lifetimes': worker_reports,
        'native_final_records': {'owner': owners, 'worker': finals, 'capacity': capacities},
        'explicit_phase_evidence_only': {'automatic_markers': automatic, 'bridge_errors': errors,
            'phase_assignment_from_stats': None, 'measurement_success': None},
        'semantics': ['RPC claimed-including-synthetic / sync-refused / owner-delivered are overlapping tables; never add them or derive raw callbacks.',
            'AH layers, actions, stages and done overlap. Only done.failed mirrors original Co rejected.',
            'stage11 observes stopping at the failed increment; it is neither a cause nor a Ready-phase label.',
            'Worker counts cover complete lifetime across owner generations; snapshots are never summed.',
            'Declared typed bytes are budgets, not encoded WAL bytes. Generic declared bytes/commands unavailable.',
            'No performance, crash, leak, phase success, or historical V25 causal conclusion is produced.']}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stderr', type=Path, required=True)
    parser.add_argument('--native', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--expected-stderr-sha256')
    parser.add_argument('--expected-native-sha256')
    parser.add_argument('--inputs-finalized', action='store_true')
    args = parser.parse_args()
    if not args.inputs_finalized:
        parser.error('caller must seal both complete inputs before --inputs-finalized')
    if args.out.resolve() in [args.stderr.resolve(), args.native.resolve()]:
        parser.error('output must differ from both inputs')
    stderr, stderr_fact = finalized_lines(args.stderr, args.expected_stderr_sha256)
    native, native_fact = finalized_lines(args.native, args.expected_native_sha256)
    report = parse(stderr, native)
    report['inputs'] = {'stderr': stderr_fact, 'native': native_fact}
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({'output': str(args.out), 'sha256': hashlib.sha256(args.out.read_bytes()).hexdigest(),
                      'coverage_complete': report['coverage_complete'], 'counter_checks_passed': report['counter_checks_passed']}))

if __name__ == '__main__':
    main()

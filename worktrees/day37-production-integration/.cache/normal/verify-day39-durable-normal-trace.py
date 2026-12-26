from argparse import Namespace
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys
import subprocess
import time

from day39_room_rpc_witness import RoomWitness

source = Path(__file__).resolve().parents[2]
scratch = Path(__file__).resolve().parent
main = source.parents[2]
view = source / '.cache/release'
out = Path(sys.argv[1]).resolve()
def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()
sys.path.insert(0, str(source/'tests/lobby'))
from LobbyProcessIntegrationTest import Acceptance
from ServiceStackFixture import AuthFixture

postgres = main/'.cache/postgresql14/root/usr'
args = Namespace(repository_root=source, descriptor=view/'shared/generated/rpc.desc',
    auth=view/'services/auth/ArenaAuth', lobby=view/'services/lobby/ArenaLobby',
    gateway=view/'services/gateway/app/ArenaServer', room=view/'services/room/worker/ArenaRoom',
    pg_bin=postgres/'lib/postgresql/14/bin', pg_share=postgres/'share/postgresql/14',
    pg_lib=postgres/'lib/x86_64-linux-gnu', report=out)

class Stack(Acceptance):
    def manifest(self, *args, **kwargs):
        result = super().manifest(*args, **kwargs)
        for node in result['nodes']:
            if node['service'] == 'room':
                node['port'] = self.witness.ports[node['nodeId']]
        return result

    def command(self, role):
        command, environment = super().command(role)
        if role == 'gateway':
            environment['ARENA_TRACE_CONTEXT'] = '1'
        if role == 'lobby':
            nodes = json.loads(environment['ARENA_ROOM_NODES'])
            for node in nodes:
                node['port'] = self.witness.ports[node['nodeId']]
            environment['ARENA_ROOM_NODES'] = json.dumps(nodes, separators=(',', ':'))
        if role == 'storage':
            assert command[1:3] == ['-m', 'services.storage.server']
            command[1:3] = ['-B', str(scratch/'observe-storage-trace.py')]
            environment['ARENA_TEST_TRACE_RECEIPTS'] = str(self.cluster.root/'trace-receipts.jsonl')
        return command, environment

    def close(self):
        # Keep the relay live until its real clients have gracefully stopped.
        # AuthFixture then samples descriptors after every relay socket is gone.
        for peer in self.peers:
            try:
                peer.close()
            except OSError:
                pass
        errors = []
        for role in ('gateway', 'lobby', *reversed(self.room_roles)):
            try:
                self.children[role].stop()
            except Exception as exc:
                errors.append(role + ': ' + type(exc).__name__)
        try:
            self.witness.close()
        except Exception as exc:
            errors.append('room witness: ' + type(exc).__name__)
        finally:
            AuthFixture.close(self)
        if errors:
            self.report.update(passed=False, service_cleanup_errors=errors)

stack = Stack(args, battle_ticks=80)
stack.witness = RoomWitness({role: stack.ports[role] for role in stack.room_roles},
                           stack.protocol)
started = time.monotonic()
result = {'status': 'failed',
    'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=source, text=True).strip(),
    'source_tracked_clean': not subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=no'], cwd=source, text=True),
    'artifacts': {str(path.relative_to(view)): sha(path) for path in
                  (args.auth, args.lobby, args.gateway, args.room, args.descriptor)},
    'storage_test_observer_sha256': sha(scratch/'observe-storage-trace.py'),
    'runner_sha256': sha(Path(__file__)),
    'room_rpc_witness_sha256': sha(scratch/'day39_room_rpc_witness.py')}
assert result['source_tracked_clean']
try:
    try:
        stack.witness.start()
        stack.setup()
        print('healthy six processes ready', flush=True)
        result['journey'] = stack.unchanged_journey()
        result['settlement'] = stack.actual_settlement()
        receipts = [json.loads(row) for row in (stack.cluster.root/'trace-receipts.jsonl').read_text().splitlines()]
        assert len(receipts) < 256
        groups = defaultdict(Counter)
        operations = Counter()
        for row in receipts:
            route = (row['method'], tuple(row['service_path']))
            traced = row['trace_sha256'] is not None
            operations[(*route,traced)] += 1
            if row['method'] in ('account.find', 'player.get'):
                assert traced and len(row['trace_sha256']) == 64
                groups[row['trace_sha256']][route] += 1
        login = Counter({
            ('account.find', ('gateway', 'lobby', 'auth', 'storage')): 1,
            ('player.get', ('gateway', 'lobby', 'storage')): 1})
        match_join = Counter({('player.get', ('gateway', 'lobby', 'storage')): 1})
        login_pairs = sum(group == login for group in groups.values())
        match_joins = sum(group == match_join for group in groups.values())
        assert (len(groups),login_pairs,match_joins) == (4,2,2), (len(groups),login_pairs,match_joins)
        result['logins'] = {'successful_tcp_and_websocket': 2,
                            'distinct_identical_header_receipt_pairs': login_pairs}
        result['match_join_player_reads_with_distinct_parents'] = match_joins
        joins_by_time = [item['trace_sha256'] for item in receipts
                         if item['method'] == 'player.get' and groups[item['trace_sha256']] == match_join]
        assert len(joins_by_time) == 2 and joins_by_time[0] != joins_by_time[1]
        primary, secondary = joins_by_time  # Fresh joins are called sequentially by the fixture.
        save_results = [item for item in receipts if item['method'] == 'match.save_result']
        assert len(save_results) == 1 and save_results[0]['service_path'] == ['lobby', 'storage']
        room_creates = [item for item in stack.witness.records
                        if item['room'] == str(stack.room) and item['incarnation'] == stack.incarnation]
        assert len(room_creates) == 1, 'Real Room did not acknowledge exactly one create for this match'
        observed_room = room_creates[0]
        physical_sample = next(sample for sample in stack.report['physical_process_samples']
                               if sample['label'] == 'independent-listeners-ready')
        worker = physical_sample['roles'][observed_room['role']]
        assert Path(worker['executable']).resolve() == args.room.resolve()
        assert worker['pid'] == result['journey']['pids'][observed_room['role']]
        observed_room['official_worker_binary_verified'] = True
        result['match_trace_receipts'] = {
            'primary_join_trace_sha256': primary,
            'secondary_join_trace_sha256': secondary,
            'room_create': room_creates[0],
            'storage_write': save_results[0],
        }
        assert room_creates[0]['trace_sha256'] == primary, 'Room create lost the primary W3C join context'
        assert save_results[0]['trace_sha256'] == primary, 'Storage settlement lost primary W3C join context'
        result['storage_receipt_counts'] = [
            {'method': method, 'path': path, 'trace_present': traced, 'count': count}
            for (method,path,traced),count in sorted(operations.items())]
        for fixture_secret in stack.secrets:
            assert not any(fixture_secret in json.dumps(row) for row in receipts)
    finally:
        stack.close()
        result['room_witness_failures'] = stack.witness.failures
        shutdowns = stack.report['shutdowns']
        result['cleanup'] = {'roles': sorted(row['role'] for row in shutdowns),
          'forced_kills': stack.report['forced_kills'],
          'private_postgres_cleaned': stack.report.get('cluster_cleaned', False),
          'parent_descriptor_delta': stack.report.get('parent_fd_final',-1)-stack.report['parent_fd_baseline'],
          'cleanup_errors': len(stack.report.get('cleanup_errors',())) + len(stack.report.get('service_cleanup_errors',())),
          'service_expected_exits': all(row.get('exit_code',0)==0 and not row.get('crash_injected',False) for row in shutdowns)}
    assert result['cleanup'] == {'roles': sorted(stack.children), 'forced_kills':0,
        'private_postgres_cleaned':True,'parent_descriptor_delta':0,'cleanup_errors':0,'service_expected_exits':True},result['cleanup']
    assert not stack.witness.failures, stack.witness.failures
    assert all(sha(view / path) == digest for path, digest in result['artifacts'].items())
    assert result['commit'] == subprocess.check_output(['git', 'rev-parse', 'HEAD'],
                                                       cwd=source, text=True).strip()
    assert not subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=no'],
                                       cwd=source, text=True)
    result['source_and_artifacts_unchanged_through_run'] = True
    result['status'] = 'passed'
finally:
    result['elapsed_seconds'] = time.monotonic()-started
    out.write_text(json.dumps(result,indent=2)+'\n')
    print('evidence',out,sha(out),flush=True)

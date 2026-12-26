from argparse import ArgumentParser, Namespace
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
parser = ArgumentParser(description='Verify durable Room and settlement trace contexts')
parser.add_argument('report', type=Path)
parser.add_argument('--restart-lobby', action='store_true')
options = parser.parse_args()
out = options.report.resolve()
if out.exists():
    parser.error('certificate already exists')
def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()
sys.path.insert(0, str(source/'tests/lobby'))
from LobbyProcessIntegrationTest import Acceptance
from ServiceStackFixture import AuthFixture, health_http
from OnlinePresenceIntegrationTest import scalar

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

    def receipts(self):
        lines = (self.cluster.root / 'trace-receipts.jsonl').read_text().splitlines()
        assert len(lines) < 256
        return [json.loads(line) for line in lines]

    def restart_lobby_after_room_started(self):
        before = self.sample('before-planned-lobby-stop')
        status = self.alice.status()
        assert status['phase'] == 3
        assert status['snapshot']['room'] == self.room and status['match'] == self.match
        before_incarnation = status['snapshot']['incarnation']
        before_players = status['snapshot']['players']
        assert all(row['method'] != 'match.save_result' for row in self.receipts())
        started = time.monotonic()
        self.children['lobby'].stop()
        first_exit = self.report['shutdowns'][-1]
        assert first_exit['role'] == 'lobby' and first_exit['exit_code'] == 0
        assert not first_exit['crash_injected']
        self.alice.close()
        self.bob.close()
        self.children['lobby'].start()
        self.until(lambda: health_http(self.ports['gateway-health'], '/health/ready')[0] == 200,
                   'Gateway readiness after planned Lobby restart', 8)

        for label, websocket in (('alice', False), ('bob', True)):
            grant_name = label + '_grant'
            prior = getattr(self, grant_name)
            peer = self.connect(websocket)
            resumed = peer.login(token=prior['token'])
            assert resumed['resumed'] and resumed['session'] == prior['session']
            assert resumed['room'] == self.room and resumed['epoch'] > prior['epoch']
            setattr(self, label, peer)
            setattr(self, grant_name, resumed)

        resumed_room = self.alice.status()
        assert resumed_room['phase'] == 3 and resumed_room['match'] == self.match
        assert resumed_room['snapshot']['incarnation'] == before_incarnation == self.incarnation
        assert set(resumed_room['snapshot']['players']) == set(before_players)
        assert resumed_room['snapshot']['players'][42]['seq'] == before_players[42]['seq']
        assert scalar(self.alice.match_status(self.alice_ticket), 9) == self.match
        assert all(row['method'] != 'match.save_result' for row in self.receipts())
        after = self.sample('after-planned-lobby-start')
        assert after['lobby'] != before['lobby']
        assert all(after[role] == pid for role, pid in before.items() if role != 'lobby')
        return {
            'before_lobby_pid': before['lobby'], 'after_lobby_pid': after['lobby'],
            'other_pids_unchanged': True, 'lobby_first_exit_code': first_exit['exit_code'],
            'case_seconds': time.monotonic() - started, 'logical_sessions_resumed': 2,
            'incarnation_unchanged': True, 'ordered_input_sequence_preserved': True,
            'game_active_and_storage_settlement_absent_after_reconnect': True,
        }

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

stack = Stack(args, battle_ticks=180 if options.restart_lobby else 80)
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
    'room_rpc_witness_sha256': sha(scratch/'day39_room_rpc_witness.py'),
    'planned_lobby_restart': options.restart_lobby}
assert result['source_tracked_clean']
try:
    try:
        stack.witness.start()
        stack.setup()
        print('healthy six processes ready', flush=True)
        result['journey'] = stack.unchanged_journey()
        admission_receipts = stack.receipts()
        if options.restart_lobby:
            result['restart'] = stack.restart_lobby_after_room_started()
            print('Lobby restarted gracefully and both logical sessions resumed', flush=True)
        result['settlement'] = stack.actual_settlement()
        receipts = stack.receipts()
        assert receipts[:len(admission_receipts)] == admission_receipts
        groups = defaultdict(Counter)
        operations = Counter()
        for row in receipts:
            route = (row['method'], tuple(row['service_path']))
            traced = row['trace_sha256'] is not None
            operations[(*route,traced)] += 1
        for row in admission_receipts:
            route = row['method'], tuple(row['service_path'])
            traced = row['trace_sha256'] is not None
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
        joins_by_time = [item['trace_sha256'] for item in admission_receipts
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
    expected_shutdowns = list(stack.children)
    if options.restart_lobby:
        expected_shutdowns.append('lobby')
    assert result['cleanup'] == {'roles': sorted(expected_shutdowns), 'forced_kills':0,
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

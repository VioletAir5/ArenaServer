from argparse import Namespace
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys
import subprocess
import time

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

postgres = main/'.cache/postgresql14/root/usr'
args = Namespace(repository_root=source, descriptor=view/'shared/generated/rpc.desc',
    auth=view/'services/auth/ArenaAuth', lobby=view/'services/lobby/ArenaLobby',
    gateway=view/'services/gateway/app/ArenaServer', room=view/'services/room/worker/ArenaRoom',
    pg_bin=postgres/'lib/postgresql/14/bin', pg_share=postgres/'share/postgresql/14',
    pg_lib=postgres/'lib/x86_64-linux-gnu', report=out)

class Stack(Acceptance):
    def command(self, role):
        command, environment = super().command(role)
        if role == 'gateway':
            environment['ARENA_TRACE_CONTEXT'] = '1'
        if role == 'storage':
            assert command[1:3] == ['-m', 'services.storage.server']
            command[1:3] = ['-B', str(scratch/'observe-storage-trace.py')]
            environment['ARENA_TEST_TRACE_RECEIPTS'] = str(self.cluster.root/'trace-receipts.jsonl')
        return command, environment

stack = Stack(args, battle_ticks=80)
started = time.monotonic()
result = {'status': 'failed',
    'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=source, text=True).strip(),
    'source_tracked_clean': not subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=no'], cwd=source, text=True),
    'artifacts': {str(path.relative_to(view)): sha(path) for path in
                  (args.auth, args.lobby, args.gateway, args.room, args.descriptor)},
    'storage_test_observer_sha256': sha(scratch/'observe-storage-trace.py'),
    'runner_sha256': sha(Path(__file__))}
assert result['source_tracked_clean']
try:
    try:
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
        result['storage_receipt_counts'] = [
            {'method': method, 'path': path, 'trace_present': traced, 'count': count}
            for (method,path,traced),count in sorted(operations.items())]
        for fixture_secret in stack.secrets:
            assert not any(fixture_secret in json.dumps(row) for row in receipts)
    finally:
        stack.close()
        shutdowns = stack.report['shutdowns']
        result['cleanup'] = {'roles': sorted(row['role'] for row in shutdowns),
          'forced_kills': stack.report['forced_kills'],
          'private_postgres_cleaned': stack.report.get('cluster_cleaned', False),
          'parent_descriptor_delta': stack.report.get('parent_fd_final',-1)-stack.report['parent_fd_baseline'],
          'cleanup_errors': len(stack.report.get('cleanup_errors',())) + len(stack.report.get('service_cleanup_errors',())),
          'service_expected_exits': all(row.get('exit_code',0)==0 and not row.get('crash_injected',False) for row in shutdowns)}
    assert result['cleanup'] == {'roles': sorted(stack.children), 'forced_kills':0,
        'private_postgres_cleaned':True,'parent_descriptor_delta':0,'cleanup_errors':0,'service_expected_exits':True},result['cleanup']
    result['status'] = 'passed'
finally:
    result['elapsed_seconds'] = time.monotonic()-started
    out.write_text(json.dumps(result,indent=2)+'\n')
    print('evidence',out,sha(out),flush=True)

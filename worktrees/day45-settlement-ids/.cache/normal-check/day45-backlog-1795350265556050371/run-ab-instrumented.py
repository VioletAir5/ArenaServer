from argparse import Namespace
from pathlib import Path
import hashlib
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile

base = Path(__file__).resolve().parent
worktree = base.parents[2]
root = worktree.parents[2]
sys.path.insert(0, str(worktree / 'tests/lobby'))
from ServiceStackFixture import ServiceStack
from hdrh.histogram import HdrHistogram
from hdrh.log import HistogramLogReader

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def read(path):
    return json.loads(path.read_text())

# Keep fallback cleanup on SIGTERM for this normal-only private harness.
def sigterm_only(process):
    process.send_signal(signal.SIGTERM)

subprocess.Popen.kill = sigterm_only
ref = Path('/home/wzt/ArenaServer/.cache/worktrees/day37-production-integration/.cache/normal/day45-current-release-1795346840292363194/release.json')
native = read(ref)
build = Path(native['view'])
assert all(sha(build / name) == value for name, value in native['ELFs'].items())
pg = root / '.cache/postgresql14/root/usr'

class Fixture(ServiceStack):
    def __init__(self, args):
        super().__init__(args, battle_ticks=120)
        with socket.socket() as port:
            port.bind(('127.0.0.1', 0))
            self.mux_port = port.getsockname()[1]
        assert self.mux_port not in self.ports.values()
        self.observation_dir = self.cluster.root / 'normal-observation'
        self.observation_dir.mkdir(mode=0o700)
        self.operations_token = secrets.token_hex(32)
        self.secrets = (*self.secrets, self.operations_token)

    def setup(self):
        if self.fixture_tag == 'collision':
            # Put a fresh private service close to the same historical keys.
            start_lobby = self.children['lobby'].start
            def start_after_seed():
                self.query("UPDATE arena.runtime_ids SET next_id=1998 WHERE namespace='match'")
                return start_lobby()
            self.children['lobby'].start = start_after_seed
        super().setup()

    def command(self, role):
        cmd, env = super().command(role)
        if role in ('gateway', 'lobby'):
            env.update(ARENA_LOBBY_INPUT_MUX_PORT=str(self.mux_port), ARENA_LOBBY_INPUT_MUX_WINDOW='16')
        if role == 'lobby' and self.fixture_tag == 'ab-profiled':
            env['ARENA_ROOM_WORKER_PROFILES'] = '[{"nodeId":"room-a","maxInflight":32,"computeThreads":4,"maxPendingBytes":4194304,"maxPendingOperations":8192,"maxRoomJobs":4,"maxRoomPendingBytes":262144,"maxRoomPendingOperations":1028,"messageBudget":257},{"nodeId":"room-b","maxInflight":32,"computeThreads":4,"maxPendingBytes":4194304,"maxPendingOperations":8192,"maxRoomJobs":4,"maxRoomPendingBytes":262144,"maxRoomPendingOperations":1028,"messageBudget":257}]'
        if role == 'lobby':
            env.update(ARENA_NORMAL_ACK_CAPTURE='1',
                       ARENA_NORMAL_ACK_OPERATIONS_PORT='0',
                       ARENA_NORMAL_ACK_REPORT_DIR=str(self.observation_dir.resolve()),
                       ARENA_NORMAL_ACK_RUN_NONCE=secrets.token_hex(16),
                       ARENA_NORMAL_ACK_SOURCE_PIN=sha(ref),
                       ARENA_OPERATIONS_TOKEN=self.operations_token)
        assert env['ARENA_TEST_CLOCK_REALTIME_NS'] == os.environ['ARENA_TEST_CLOCK_REALTIME_NS'], role
        assert env['ARENA_TEST_CLOCK_MONOTONIC_NS'] == os.environ['ARENA_TEST_CLOCK_MONOTONIC_NS'], role
        assert os.environ['LD_PRELOAD'] == env['LD_PRELOAD'], role
        return cmd, env

def prove_histograms(path, summary, terminals):
    hdr = summary['hdr']['series']
    for name, item in hdr.items():
        if item['count'] == 0:
            assert item['path'] is None
            continue
        reader = HistogramLogReader(str(path / item['path']), HdrHistogram(1, 300_000_000_000, 3))
        try:
            histogram = reader.get_next_interval_histogram()
            assert histogram.get_total_count() == item['count'], name
            assert reader.get_next_interval_histogram() is None, name
        finally:
            reader.close()
    replied = sum(row.get('result', {}).get('samples', {}).get('intended_due_to_reply_ns', {}).get('count', 0)
                  for row in terminals)
    assert hdr['due-reply']['count'] == replied
    for name, latency in summary['successful_scenario_latency_ns'].items():
        assert hdr['scenario-' + name]['count'] == latency['count']
    return dict(logs=sum(item['count'] > 0 for item in hdr.values()), replies=replied)

def run_trial(tag, cohorts, period_ms, inflight, band_count, band_spacing):
    output = base / tag
    output.mkdir(mode=0o700)
    trace = output / 'client'
    args = Namespace(repository_root=worktree, descriptor=build/'shared/generated/rpc.desc',
        auth=build/'services/auth/ArenaAuth', lobby=build/'services/lobby/ArenaLobby',
        gateway=build/'services/gateway/app/ArenaServer', room=build/'services/room/worker/ArenaRoom',
        pg_bin=pg/'lib/postgresql/14/bin', pg_share=pg/'share/postgresql/14', pg_lib=pg/'lib/x86_64-linux-gnu',
        report=output/'fixture.json')
    stack = Fixture(args)
    stack.fixture_tag = tag

    def graceful_db_close():
        if (stack.cluster.data / 'postmaster.pid').exists():
            stack.cluster.stop_server()
        stack.cluster.tmp.cleanup()

    stack.cluster.close = graceful_db_close
    result = {}
    try:
        stack.setup()
        stack.query('''
            INSERT INTO arena.account(account_id, account_name, password_digest)
            SELECT 50000 + n, 'day45bot-' || n, password_digest
            FROM generate_series(1, %s) AS n
            CROSS JOIN (SELECT password_digest FROM arena.account WHERE account_name = 'alice') AS seed
        ''', (2 * cohorts,))
        stack.query('''
            INSERT INTO arena.player(player_id, account_id, display_name, mmr)
            SELECT 70000 + n, 50000 + n, 'Day45 Bot ' || n,
                   100 + (((n - 1) / 2) %% %s) * %s
            FROM generate_series(1, %s) AS n
        ''', (band_count, band_spacing, 2 * cohorts))
        with tempfile.TemporaryDirectory(dir=output, prefix='fixture-creds-') as tmp:
            private = Path(tmp) / 'accounts.json'
            fd = os.open(private, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w') as stream:
                json.dump({'accounts': [dict(account=f'day45bot-{i}', password=stack.password)
                           for i in range(1, 2 * cohorts + 1)]}, stream)
            cmd = [sys.executable, '-B', str(worktree / 'tools/load/BusinessCohortLoad.py'),
                   '--port', str(stack.ports['gateway']), '--accounts-file', str(private), '--seed', '1927',
                   '--input-events', '8', '--rate', '3' if tag in ('balanced', 'sustained', 'collision', 'full', 'ab-default', 'ab-profiled') else '10', '--cohort-timeout', '30',
                   '--cohorts', str(cohorts), '--period-ms', str(period_ms), '--inflight', str(inflight),
                   '--report-dir', str(trace), '--hdr']
            with subprocess.Popen(cmd, cwd=worktree, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True) as process, (output / 'pidstat.log').open('w') as cpu_log:
                with subprocess.Popen(['pidstat', '-u', '-r', '-p', str(process.pid), '1'],
                                      stdout=cpu_log, stderr=cpu_log, env=dict(os.environ, LC_ALL='C')) as monitor:
                    try:
                        stdout, stderr = process.communicate()
                    finally:
                        if monitor.poll() is None:
                            monitor.terminate()
                    client = Namespace(returncode=process.returncode, stdout=stdout, stderr=stderr)
        (output / 'client-exit.json').write_text(json.dumps(dict(returncode=client.returncode,
            stdout_json=json.loads(client.stdout) if client.stdout else None, stderr_present=bool(client.stderr), stderr_kind=client.stderr.splitlines()[-1].split(':')[0] if client.stderr else None)) + '\n')
        assert (trace / 'summary.json').is_file(), (client.returncode, client.stdout[:140])
        summary = read(trace / 'summary.json')
        assert summary == json.loads(client.stdout) and not client.stderr
        with (trace / 'cohorts.jsonl').open() as rows:
            terminals = [json.loads(line) for line in rows]
        state_counts = {}
        for row in terminals:
            key = row.get('result', {}).get('reason', row['state'])
            state_counts[key] = state_counts.get(key, 0) + 1
        histograms = prove_histograms(trace, summary, terminals)
        db = stack.query('''
            WITH selected AS (
                SELECT m.match_id, count(*) AS members, count(DISTINCT floor((p.player_id - 70001) / 2)) AS groups
                FROM arena.game_match AS m JOIN arena.match_player AS mp USING (match_id)
                JOIN arena.player AS p USING (player_id)
                WHERE p.player_id > 70000 AND p.player_id <= %s AND m.state = 'completed'
                GROUP BY m.match_id
            )
            SELECT count(*), count(*) FILTER (WHERE members = 2 AND groups = 1),
                (SELECT count(*) FROM arena.settlement AS s JOIN selected USING (match_id)
                 WHERE s.state = 'committed'),
                (SELECT count(*) FROM arena.outbox AS o JOIN arena.settlement AS s USING (settlement_id)
                 JOIN selected USING (match_id))
            FROM selected
        ''', (70000 + 2 * cohorts,))[0]
        if tag == 'collision':
            original = stack.query("SELECT settlement_id,match_id FROM arena.settlement "
                                   "WHERE settlement_id IN (2001,2002,2005,2006) ORDER BY settlement_id")
            result['legacy'] = [[int(a),int(b)] for a,b in original]
            new_ids = stack.query("SELECT s.settlement_id FROM arena.settlement AS s "
                                  "JOIN arena.match_player AS p USING (match_id) "
                                  "WHERE p.player_id > 70000 GROUP BY s.settlement_id ORDER BY s.settlement_id")
            result['new_settlement_ids'] = [int(row[0]) for row in new_ids]
        result.update(tag=tag, client_exit=client.returncode, summary=summary,
                      result_counts=state_counts, hdr_check=histograms,
                      persisted=dict(matches=db[0], matched_expected_pair=db[1],
                                     committed_settlements=db[2], outbox_rows=db[3]),
                      binary_pin=sha(ref), binary_source=native['source_commit'],
                      summary_sha256=sha(trace/'summary.json'), cohorts_sha256=sha(trace/'cohorts.jsonl'))
    finally:
        stack.close()
        args.report.write_text(json.dumps(stack.report, indent=2) + '\n')
    result['graceful'] = (stack.report.get('cluster_cleaned') is True
                         and not stack.report.get('cleanup_errors') and not stack.report.get('service_cleanup_errors')
                         and stack.report.get('forced_kills') == 0
                         and len(stack.report['shutdowns']) == 6)
    (output / 'verification.json').write_text(json.dumps(result, indent=2) + '\n')
    print(tag, result['result_counts'], result['persisted'], 'graceful', result['graceful'], flush=True)
    return result

parameters = {
    'first': (12, 700, 16, 12, 700),
    'repeat': (12, 700, 16, 12, 700),
    'steady': (96, 700, 32, 16, 600),
    'balanced': (96, 700, 32, 16, 600),
    'sustained': (48, 2000, 16, 16, 600),
    'collision': (8, 2000, 16, 16, 600),
    'ab-default': (900, 2000, 16, 16, 600),
    'ab-profiled': (900, 2000, 16, 16, 600),
    'full': (10000, 2000, 16, 16, 600),
}
for mode in sys.argv[1:]:
    run_trial(mode, *parameters[mode])

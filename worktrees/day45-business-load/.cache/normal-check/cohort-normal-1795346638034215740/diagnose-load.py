import argparse
import hashlib
import json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('trial', type=Path)
args = parser.parse_args()
trial = args.trial
directory = trial / 'client'
summary = json.loads((directory/'summary.json').read_text())

def quantiles(rows):
    rows = sorted(rows)
    return {f'p{p}': rows[(p * len(rows) + 99) // 100 - 1] for p in (50, 95, 99)} | {'max': rows[-1]} if rows else {}

busy, lag, send, reply, ack, pending_overlap_ns = [], [], [], [], [], []
for path in sorted(directory.glob('*/requests.jsonl'), key=lambda f: int(f.parent.name)):
    cohort = int(path.parent.name)
    with path.open() as stream:
        rows = [row for line in stream if (row := json.loads(line))['phase'] == 'inputs']
    by_due = sorted(rows, key=lambda row: row['intended_due_ns'])
    previous = {}
    for row in by_due:
        due = row['intended_due_ns']
        lag.append(row['scheduler_seen_ns'] - due)
        if row['outcome'] == 'not_sent_busy':
            busy.append((cohort, row['event']))
            prior = previous.get(row['bot'])
            if prior is not None:
                pending_overlap_ns.append(prior['terminal_ns'] - row['scheduler_seen_ns'])
        if row.get('send_started_ns') is not None:
            previous[row['bot']] = row
            send.append(row['send_started_ns'] - due)
            if row.get('reply_received_ns') is not None:
                reply.append(row['reply_received_ns'] - row['send_started_ns'])
                if row.get('write_completed_ns') is not None:
                    ack.append(row['reply_received_ns'] - row['write_completed_ns'])
out = {
    'run_sha256': hashlib.sha256((directory/'summary.json').read_bytes()).hexdigest(),
    'busy_count': len(busy), 'first_busy': busy[0] if busy else None,
    'busy_with_prior_rpc_still_unfinished': sum(ns > 0 for ns in pending_overlap_ns),
    'scheduler_seen_minus_due_ns': quantiles(lag),
    'send_start_minus_due_ns': quantiles(send),
    'reply_minus_send_start_ns': quantiles(reply),
    'reply_minus_frame_write_ns': quantiles(ack),
    'process_cpu_fraction_of_one_core': summary['process_cpu_fraction_of_one_core'],
    'shared_host_cpu_busy_fraction': summary['shared_host_cpu_busy_fraction'],
}
(trace := trial/'input-timing-diagnosis.json').write_text(json.dumps(out, indent=2) + '\n')
print(trace)
print(json.dumps(out))

from pathlib import Path
from collections import Counter
import hashlib
import json
import sys

run = Path(sys.argv[1])
path = run / 'read-only-health-samples.ndjson'
raw = path.read_bytes()
samples = [json.loads(line) for line in raw.splitlines()]
assert len(samples) > 2
assert all(a['monotonic_after_ns'] <= b['monotonic_before_ns'] for a, b in zip(samples, samples[1:]))
startup = next(i for i,sample in enumerate(samples)
               if all(sample.get(role, {}).get('ready') is True for role in ('gateway', 'lobby')))
steady = [sample for sample in samples[startup:] if not any(sample.get(role, {}).get('draining') is True for role in ('gateway', 'lobby'))]
def values(sample):
    return tuple(sample.get(role, {}).get('ready') for role in ('gateway', 'lobby'))
counts = Counter(str(values(sample)) for sample in steady)
false = [sample for sample in steady if False in values(sample)]
active = [sample for sample in false if all(sample.get(role, {}).get('draining') is False for role in ('gateway', 'lobby'))]
result = {
    'scope': 'Read-only 250 ms polling of private HTTP readiness endpoints from the first observed both-ready sample, excluding observed drain. Does not identify the causal native RPC health response.',
    'sample_count': len(samples),
    'pairs_after_startup_before_observed_drain': dict(counts),
    'unready_samples_while_both_explicitly_not_draining': active,
    'raw_sample_sha256': hashlib.sha256(raw).hexdigest(),
}
dest = run / 'read-only-health-audit.json'
dest.write_text(json.dumps(result, indent=2) + chr(10))
print(dest, len(samples), dict(counts), len(active))

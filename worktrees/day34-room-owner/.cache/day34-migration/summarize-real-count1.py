from pathlib import Path
import hashlib,json
base=Path('.cache/day34-migration/real-count1-1');e=json.loads((base/'evidence.json').read_text());r=json.loads((base/'report.json').read_text())
summary={k:e[k] for k in ['passed','sources_unchanged','binaries_unchanged','owned_pid_joins']}
summary.update(binary_artifacts=len(e['binary_before']),source_files=len(e['source_before']),
 role_boundaries=r['role_boundaries'],stale_epoch=r['stale_epoch'],replay_verified=r['replay_verified'],
 sampled_max=r['resource_sampled_max'],migration_directions=r['migration_directions'],
 admin_rejections=r['rpc_rejection_counts'],shutdown_roles=[v['role'] for v in r['shutdowns']],
 phases=[v['phase'] for v in r['migration_cases'][0]['phase_observations']],
 evidence_sha256=hashlib.sha256((base/'evidence.json').read_bytes()).hexdigest())
print(json.dumps(summary))
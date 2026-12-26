from pathlib import Path
import json
p=Path('.cache/day34-migration/real-count1000-20261104-112942/report.json');d=json.loads(p.read_text());print('keys',list(d));
for k in ['passed','full_count_gate','unique_room_count','migration_count','applied_controls','duplicate_attempts_preserved','lost_controls','duplicated_applications','stale_epoch','latency','parent_fd_baseline','parent_fd_final','forced_kills','remaining_owned_pids','artifacts','logs','cluster_cleaned','migration_directions','resources','token_renewals','in_room_renewal_verified']:
 if k in d:print(k,json.dumps(d[k],indent=2)[:9000])
print('replay histories',len(d.get('replay_verified',[])));print('replay_example',json.dumps(d.get('replay_verified',[{}])[0],indent=2)[:4000])
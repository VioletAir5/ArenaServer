from pathlib import Path
import json,shutil
r=Path.cwd();out=r/'.cache/day34-real/normal-full-20261104-005209/interim';out.mkdir(exist_ok=True)
for name in ['room-migration-process-report.json','room-migration-fault-report.json','room-migration-process-report.progress.json']:
 p=r/'build/tests/lobby'/name
 if p.exists():shutil.copy2(p,out/name)
p=out/'room-migration-process-report.json';d=json.loads(p.read_text());keep=['passed','migration_count','unique_room_count','requested_rooms','not_run_room_count','error','failure_locations','token_renewal_count','in_room_renewal_verified','forced_kills','cluster_cleaned','remaining_owned_pids','parent_fd_baseline','parent_fd_final'];print(json.dumps({k:d.get(k) for k in keep},indent=2))
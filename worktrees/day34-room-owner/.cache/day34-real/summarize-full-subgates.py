from pathlib import Path
import json
root=Path.cwd();out=root/'.cache/day34-real/normal-full-20261104-124050'
result={}
for short,name in [('migration','room-migration-process-report.json'),('fault','room-migration-fault-report.json')]:
 p=root/'build/tests/lobby'/name;d=json.loads(p.read_text());result[short]={k:d.get(k) for k in ['passed','completed_rooms','requested_rooms','latency','lost_controls','double_applied_controls','parent_fd_baseline','parent_fd_after_report_validation','forced_kills','remaining_owned_processes']}
 result[short]['report_keys']=list(d.keys())
 print(json.dumps({short:result[short]}))
src=(root/'.cache/day34-real/watch-current-restart.py').read_text().replace('restart-normal-20261104-121353','normal-full-20261104-124050')
(root/'.cache/day34-real/watch-full-restart.py').write_text(src)

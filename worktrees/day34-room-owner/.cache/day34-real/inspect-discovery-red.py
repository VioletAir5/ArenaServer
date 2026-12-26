from pathlib import Path
import json
p=Path('.cache/day34-real/interrupted-remainder-20261104-103241/reports/runtime/config-discovery-report.json');d=json.loads(p.read_text());print('keys',list(d));
for k in ['cases','error','failure_locations','failure_health','route_switch_stage','logs','resources','shutdowns']:
 if k in d: print(k,json.dumps(d[k],indent=2)[:10000])
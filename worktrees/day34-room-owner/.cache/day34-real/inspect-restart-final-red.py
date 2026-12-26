from pathlib import Path
import json
p=Path('.cache/day34-real/restart-normal-20261104-115515/report.json');d=json.loads(p.read_text());
for k in ['error','current_case','baseline','final_phase_observations','token_renewals']:
 print(k,json.dumps(d.get(k),indent=2)[:9000])
print('failed logicals',json.dumps([r for r in d['logical_operations'] if r['status']!='succeeded'],indent=2)[:10000])
print('raw tail',json.dumps(d['raw_attempts'][-12:],indent=2)[:9000])
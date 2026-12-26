from pathlib import Path
import json,re
r=json.loads(Path('.cache/day34-migration/real-count1000-20261103-232350/report.json').read_text());d=Path(r['logs'])
for name in ['gateway-1.log','lobby-1.log','auth-1.log','storage-1.log']:
 print('\nFILE',name)
 for x in (d/name).read_text(errors='replace').splitlines()[-24:]:
  x=re.sub(r'eyJ[A-Za-z0-9_.-]+','[jwt-redacted]',x);print(x[:1100])
print('lastcases',str(r['cases'][-6:])[:3000])
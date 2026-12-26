from pathlib import Path
import json,re
r=json.loads(Path('.cache/gateway-startup-lifetime/config-discovery-after-fix-red.json').read_text());text=r['gateway_log_tail'];print(re.sub(r'eyJ[A-Za-z0-9_.-]+','[jwt-redacted]',text[-3100:]))
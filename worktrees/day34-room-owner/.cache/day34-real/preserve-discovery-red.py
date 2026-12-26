from pathlib import Path
import json,hashlib,shutil,time
root=Path.cwd();base=root/'.cache/day34-real/interrupted-remainder-20261104-103241';out=base/'discovery-red-preserved';out.mkdir(exist_ok=True)
p=base/'reports/runtime/config-discovery-report.json';r=json.loads(p.read_text())
artifacts=[p,base/'ctest.log',base/'source-before.json',base/'binary-before.json']
artifacts.extend(Path(r['logs']).glob('*'))
for path in r.get('artifacts',[]):artifacts.append(Path(path))
items={}
for p in artifacts:
 if p.is_file():
  target=out/('logs' if p.parent.name.endswith('-logs') else 'evidence')/p.name
  target.parent.mkdir(exist_ok=True);data=p.read_bytes();target.write_bytes(data)
  items[str(p)]=dict(copy=str(target),source_sha256=hashlib.sha256(data).hexdigest(),copy_sha256=hashlib.sha256(target.read_bytes()).hexdigest())
green=root/'.cache/gateway-ready-publication/full-discovery-report.json';g=json.loads(green.read_text())
audit=dict(scope='read-only preservation of ordinary RuntimeConfigDiscovery RED; no rerun',
 observed_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
 red=dict(current_case=r['current_case'],error=r['error'],failure_locations=r['failure_locations'],
  failure_health=r['failure_health_observations'],passed_cases=[x['name'] for x in r['cases']]),
 previous_green=dict(passed=g['passed'],case_count=len(g['cases']),
  case4=next(x for x in g['cases'] if x['name']=='no_ready_nodes_no_fallback_and_reversible_quiesce')),
 hash_differences={key:dict(green=g.get('source_hashes',{}).get(key),red=value)
  for key,value in r['source_hashes'].items() if g.get('source_hashes',{}).get(key)!=value},
 preserved=items)
(out/'audit.json').write_text(json.dumps(audit,indent=2)+'\n')
print(json.dumps(dict(preserved=len(items),audit=str(out/'audit.json'),hash_differences=audit['hash_differences']),indent=2))
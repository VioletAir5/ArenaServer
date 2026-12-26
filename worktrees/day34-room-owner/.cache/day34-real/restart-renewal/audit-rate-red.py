from pathlib import Path
import datetime,hashlib,json,re,collections,statistics,subprocess
root=Path.cwd();out=root/'.cache/day34-real/normal-full-20261104-124050/discovery-rate-red-preserved';out.mkdir(exist_ok=True)
rpath=root/'build/tests/runtime/config-discovery-report.json';report=json.loads(rpath.read_text());logs=Path(report['logs']);preserved={}
for path in [rpath,*logs.iterdir()]:
 if path.is_file():
  dest=out/('logs' if path.parent==logs else 'evidence')/path.name;dest.parent.mkdir(exist_ok=True)
  data=path.read_bytes();dest.write_bytes(data);preserved[str(path)]=dict(copy=str(dest),sha256=hashlib.sha256(data).hexdigest())
text=(logs/'gateway-1.log').read_text();pattern=re.compile(r'^\[([^\]]+)\].*event=request_start connection_id=(\d+) request_id=(\d+) msg_id=(\d+)')
rows=[]
for line in text.splitlines():
 m=pattern.search(line)
 if m:
  stamp=datetime.datetime.fromisoformat(m[1]);rows.append(dict(at=stamp,connection=int(m[2]),request=int(m[3]),message=int(m[4])))
conn=[x for x in rows if x['connection']==2];tokens=200.;last=conn[0]['at'];sim=[]
for x in conn:
 elapsed=(x['at']-last).total_seconds();tokens=min(200.,tokens+max(0.,elapsed)*100.);last=x['at']
 admitted=tokens>=1;before=tokens
 if admitted:tokens-=1
 sim.append(dict(request=x['request'],at=str(x['at']),available_before=round(before,6),simulated_admit=admitted,remaining=round(tokens,6)))
bins=collections.Counter(int((x['at']-conn[0]['at']).total_seconds()*2) for x in conn)
intervals=[(b['at']-a['at']).total_seconds()*1000 for a,b in zip(conn,conn[1:])]
rejections=dict((name,int(count)) for name,count in re.findall(r'connection_rejections reason=(\w+) count=(\d+)',text))
audit=dict(scope='read-only reconstruction of the exact ordinary full-suite RuntimeConfigDiscovery RED; no rerun',
 failed_stage=report['current_case'],failure=report['error'],locations=report['failure_locations'],
 connection=dict(id=2,transport='TCP',first=str(conn[0]['at']),last=str(conn[-1]['at']),requests=len(conn),
  first_id=conn[0]['request'],last_id=conn[-1]['request'],message_counts=dict(collections.Counter(x['message'] for x in conn)),
  elapsed_ms=(conn[-1]['at']-conn[0]['at']).total_seconds()*1000,
  interval_ms=dict(min=min(intervals),median=statistics.median(intervals),max=max(intervals)),
  half_second_bins=[dict(start_offset_ms=k*500,requests=bins[k]) for k in sorted(bins)]),
 production_bucket=dict(capacity=200.,refill_per_second=100.,exhausted='Close',
  source='services/gateway/app/main.cpp PacketRatePolicy(200.0,100.0); services/gateway/src/net/PacketRatePolicy.cpp'),
 log_timestamp_simulation=dict(resolution_ms=1,note='Civil log time has the same-rate monotonic origin but is rounded to milliseconds; inspect occurs before request_start logging. Native rejection counters and EOF are direct evidence; token replay is corroboration with that timing uncertainty.',
  rows=sim,first_simulated_exhaustion=next((x for x in sim if not x['simulated_admit']),None)),
 rejections=rejections,canonical_terminal_events=[line for line in (logs/'lobby-1.log').read_text().splitlines() if 'phase=Settling' in line or 'phase=Finished' in line or 'event=room_result' in line],
 test_poll=dict(source='ConfigDiscoveryIntegrationTest.py::until',interval_ms=5,consumer='PersistentGatewayTest.py::finished -> peer.status',unchanged_completion_timeout_seconds=30),
 preserved=preserved)
(out/'audit.json').write_text(json.dumps(audit,indent=2)+'\n')
print(json.dumps({k:audit[k] for k in ('connection','rejections','canonical_terminal_events')},indent=2))
print(json.dumps(dict(last_simulated=sim[-4:],first_simulated_exhaustion=audit['log_timestamp_simulation']['first_simulated_exhaustion'],audit=str(out/'audit.json')),indent=2))
inv=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True))
cmd=next(t['command'] for t in inv['tests'] if t['name']=='RuntimeConfigDiscovery').copy()
cmd[cmd.index('--report')+1]=str(out/'reproduction-report.json');cmd.extend(['--through','real_gateway_account_ids_match_result_on_node_a'])
(out/'first-case-command.json').write_text(json.dumps(cmd,indent=2)+'\n')
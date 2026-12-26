from pathlib import Path
import hashlib,json,re,subprocess,time
root=Path.cwd();out=root/'.cache/day34-real'/('discovery-first-case-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
inv=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True))
original=next(t['command'] for t in inv['tests'] if t['name']=='RuntimeConfigDiscovery').copy()
assert '--through' not in original
paths=[root/n for n in ('tests/runtime/ConfigDiscoveryIntegrationTest.py','tests/lobby/ServiceStackFixture.py','tests/storage/PersistentGatewayTest.py','services/gateway/app/main.cpp','services/gateway/src/net/PacketRatePolicy.cpp')]
paths.extend(root/n for n in ('build/services/gateway/app/ArenaServer','build/services/lobby/ArenaLobby','build/services/room/worker/ArenaRoom','build/services/auth/ArenaAuth'))
def manifest():return {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
before=manifest();rows=[];started=time.monotonic()
print(json.dumps(dict(starting='diagnostic only: unchanged original first business case, at most three isolated attempts',output=str(out))),flush=True)
for index in range(1,4):
 sub=out/('attempt-'+str(index));sub.mkdir();cmd=original.copy()
 cmd[cmd.index('--report')+1]=str(sub/'report.json');cmd.extend(['--through','real_gateway_account_ids_match_result_on_node_a'])
 (sub/'command.json').write_text(json.dumps(cmd,indent=2)+'\n')
 with (sub/'run.log').open('w') as log:result=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=100)
 report=json.loads((sub/'report.json').read_text());gateway=Path(report['logs'])/'gateway-1.log';text=gateway.read_text()
 counts=dict((name,int(count)) for name,count in re.findall(r'connection_rejections reason=(\w+) count=(\d+)',text))
 row=dict(attempt=index,exit_code=result.returncode,error=report.get('error'),partial_debug_scope=report.get('partial_debug_scope'),
  passed_first_case_only=report['passed'],cases=len(report['cases']),rejections=counts,
  parent_fd_baseline=report['parent_fd_baseline'],parent_fd_final=report['parent_fd_final'],cluster_cleaned=report['cluster_cleaned'],
  report=str(sub/'report.json'),logs=report['logs'])
 rows.append(row);print(json.dumps(row),flush=True)
 if result.returncode!=0:break
proof=dict(scope='DIAGNOSTIC PARTIAL ONLY: no source edits or policy/deadline changes; green first case is not normal acceptance',
 reproduced_rate_close=any(r['rejections'].get('packet_rate_exceeded',0)>0 and not r['passed_first_case_only'] for r in rows),
 attempts=rows,sources_and_binaries_unchanged=before==manifest(),hashes=before,elapsed_seconds=time.monotonic()-started)
(out/'evidence.json').write_text(json.dumps(proof,indent=2)+'\n');print(str(out/'evidence.json'),flush=True)
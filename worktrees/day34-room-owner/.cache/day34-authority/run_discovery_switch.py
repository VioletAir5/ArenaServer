from pathlib import Path
import subprocess,time,json,hashlib,os
root=Path.cwd();out=root/'.cache/day34-storage'/('switch-diagnostic-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True);inventory=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True));cmd=next(t['command'] for t in inventory['tests'] if t['name']=='RuntimeConfigDiscovery');cmd[cmd.index('--report')+1]=str(out/'report.json');cmd+=['--through','switch_to_b_preserves_old_inflight_and_routes_new_business'];source=['tests/runtime/ConfigDiscoveryIntegrationTest.py','services/storage/server.py','services/lobby/src/LobbyService.cpp','services/auth/src/AuthService.cpp','services/gateway/app/main.cpp'];r={'source_before':{p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in source},'argv':cmd,'diagnostic_only':True};start=time.monotonic()
with (out/'run.log').open('w') as f:
 try:r['exit']=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=100).returncode
 except subprocess.TimeoutExpired:r['exit']='timeout'
r.update(seconds=time.monotonic()-start,source_after={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in source});r['source_stable']=r['source_before']==r['source_after'];(out/'evidence.json').write_text(json.dumps(r,indent=2))
if (out/'report.json').exists():
 data=json.loads((out/'report.json').read_text());print(json.dumps({k:data.get(k) for k in ['passed','error','current_case','route_switch_stage','failure_locations','failure_health_observations','cluster_cleaned','parent_fd_baseline','parent_fd_final']},indent=2))
print(json.dumps({'evidence':str((out/'evidence.json').relative_to(root)),'exit':r['exit'],'seconds':r['seconds'],'source_stable':r['source_stable']}));raise SystemExit(0 if r['exit']==0 else 1)
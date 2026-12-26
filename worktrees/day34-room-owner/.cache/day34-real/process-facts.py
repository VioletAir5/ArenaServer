from pathlib import Path
import json,shutil,time
root=Path.cwd();out=root/'.cache/day34-real/process-smoke-2'
p=root/'build/tests/lobby/lobby-process-report.json';r=json.loads(p.read_text());shutil.copyfile(p,out/p.name)
facts={key:r.get(key) for key in ['passed','scope','forced_kills','parent_fd_baseline','parent_fd_final','cluster_cleaned','cleanup_errors','service_cleanup_errors','owned_child_pids','shutdowns','room_shutdowns']}
facts['cases']=r.get('cases');facts['process_samples']=len(r.get('physical_process_samples',[]));facts['logs_type']=type(r.get('logs')).__name__
(out/'facts.json').write_text(json.dumps(facts,indent=2)+'\n')
print(json.dumps(facts,indent=2))
main=Path('/home/wzt/ArenaServer/.cache/64day-progress.json');progress=json.loads(main.read_text());active=progress['active_work']
active.update(status='real Room worker/RPC + single Authority writer integrated in uncommitted source; focused baseline and six-process business journey passed; full Day34 gates pending',uncommitted=True,pushed=False,focused_component_tests=103,worker_client_coordinator_tests=21,service_tests=18,architecture_contract_cases=68,launcher_unit_cases=16,real_six_process={'ctest':'LobbyProcessAcceptance','passed':True,'seconds':31.39,'evidence':str(out/'evidence.json')},pending=['1000 distinct Room migrations and P99<=2s','phase crash<=10s matrix','delayed old worker reply and split brain negatives','independent control/data jobs and physical cache hints','normal modified-scope regression, commit/push; graph pending'])
progress['last_goal_turn_classification']='progress: real Room pipeline integrated and built; 103 focused components +21 worker/client/coordinator +18 Service passed, architecture68 and launcher16 passed; real six-process journey/restarts/PG settlement/replay passed31.39s; uncommitted Day34 not accepted'
progress['updated_unix_ns']=time.time_ns();main.write_text(json.dumps(progress,ensure_ascii=False,indent=2)+'\n')
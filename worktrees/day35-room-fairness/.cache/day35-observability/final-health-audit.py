from pathlib import Path
import json,hashlib,subprocess,os
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');cache=root/'.cache/day35-observability';sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
red=cache/'verification-20261105-212734';green=cache/'green-resume-20261105-213057';boundary=cache/'boundary-20261105-213421';r=json.loads((red/'red/classification-audit.json').read_text());g=json.loads((green/'evidence.json').read_text());b=json.loads((boundary/'evidence.json').read_text());a=json.loads((green/'green/compiled-scope-audit.json').read_text())
assert r['red_accepted'] and g['green_failed']==['ArchitectureBoundaryContract'] and b['failed']==['ArchitectureBoundaryContract']
assert all(sha(root/p)==h for p,h in b['source_after'].items());assert all(sha(p)==h for p,h in a['artifacts'].items()) and all(sha(p)==v['sha256'] for p,v in a['generated_files'].items())
processes=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit() or int(p.name)==os.getpid():continue
 try:cmd=(p/'cmdline').read_bytes().replace(bytes([0]),b' ').decode(errors='replace')
 except (FileNotFoundError,PermissionError,ProcessLookupError):continue
 if str(root/'tests/architecture/BoundaryContractTest.py') in cmd or str(root/'tests/architecture/BoundaryLint.py') in cmd or str(root/'build/tests/room/arena_room_worker_tests') in cmd:processes.append({'pid':int(p.name),'command':cmd})
assert not processes,processes
summary={'status':'HEALTH REAL RED->Worker28GREEN, BoundaryLintGREEN; ArchitectureBoundaryContract TIMEOUT60 remains hard verification gap','head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'source4_sha256':b['source_after'],'red_evidence':str(red/'evidence.json'),'red_derived_classification':str(red/'red/classification-audit.json'),'green_worker28_evidence':str(green/'evidence.json'),'boundary_fixture_failure_preserved':True,'boundary_timeout_evidence':str(boundary/'evidence.json'),'contract_timeout_seconds':60,'red_fresh_actual_tus':g['red_fresh_tus'],'green_fresh_actual_tus':g['green_fresh_tus'],'native_and_generated_unchanged_since_worker28':True,'scope_only4_modified':set(subprocess.check_output(['git','diff','--name-only'],cwd=root,text=True).splitlines())==set(b['source_after']),'owned_test_processes_remaining':processes,'diff_check':subprocess.run(['git','diff','--check'],cwd=root,capture_output=True).returncode,'no_commit_push_or_perf_san':True,'graph_status':'pending; four source/test files uncommitted, contract validation incomplete; Root owns graph synchronization'}
(cache/'final-health-review.json').write_text(json.dumps(summary,indent=2)+'\n');print(json.dumps(summary,indent=2))
from pathlib import Path
import os,subprocess,json,sys,hashlib,time,xml.etree.ElementTree as ET
out=Path(sys.argv[1]);run='--run' in sys.argv;build=Path(json.loads((out/'pre-run.json').read_text())['build_root']);scope=json.loads((out/'compiled-scope-audit.json').read_text());assert scope['all_actual_tus_have_asan_ubsan'] and scope['linked_static_libraries_all_from_this_asan_build'] and scope['project_and_gtest_actual_sources_stable']
env=os.environ.copy();env['ASAN_OPTIONS']='detect_leaks=1:halt_on_error=1';env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1';assert not env.get('LD_PRELOAD')
listing=['ctest','--test-dir',str(build),'-N','--show-only=json-v1','-R','^RoomWorker[.]']
result=subprocess.run(listing,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=30);(out/'ctest-list.json').write_text(result.stdout);(out/'ctest-list.stderr.log').write_text(result.stderr);assert result.returncode==0;manifest=json.loads(result.stdout);names=[t['name'] for t in manifest['tests']];assert len(names)==27 and len(set(names))==27,names
for test in manifest['tests']:
 assert not any(p['name']=='DISABLED' and p['value'] for p in test.get('properties',[])),test['name']
print(json.dumps({'stage':'registered_manifest','tests':len(names),'disabled':0,'run':run}),flush=True)
if not run:raise SystemExit(0)
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();source_hashes={row['file']:row['sha256'] for row in scope['tracked_actual_dependencies']+scope['generated_dependencies']};library_hashes={row['file']:row['sha256'] for row in scope['libraries']};assert all(sha(p)==h for p,h in source_hashes.items());assert all(sha(p)==h for p,h in library_hashes.items());binary=build/'tests/room/arena_room_worker_tests';assert sha(binary)==scope['binary_sha256'];fd=lambda:len(list(Path('/proc/self/fd').iterdir()));before=fd()
cmd=['ctest','--test-dir',str(build),'-R','^RoomWorker[.]','-j1','--no-tests=error','--timeout','60','--output-on-failure','--output-junit',str(out/'junit.xml')]
start=time.monotonic();forced=False
with (out/'ctest.log').open('w') as log:
 child=subprocess.Popen(cmd,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 print(json.dumps({'stage':'ctest_running','pid':child.pid,'guard_seconds':300,'args':cmd}),flush=True)
 try:rc=child.wait(timeout=300)
 except subprocess.TimeoutExpired:
  import signal
  forced=True;os.killpg(child.pid,signal.SIGTERM)
  try:child.wait(timeout=10)
  except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
  rc=124
xml=ET.parse(out/'junit.xml').getroot() if (out/'junit.xml').is_file() else None;cases=list(xml.iter('testcase')) if xml is not None else [];actual=[p.get('name') for p in cases];failed=[p.get('name') for p in cases if p.find('failure') is not None or p.find('error') is not None];skipped=[p.get('name') for p in cases if p.find('skipped') is not None];after=fd();sources_stable=all(sha(p)==h for p,h in source_hashes.items());libraries_stable=all(sha(p)==h for p,h in library_hashes.items());binary_stable=sha(binary)==scope['binary_sha256']
report={'scope':'27 registered RoomWorker CTests; all29actualTUs freshly ASan+UBSan instrumented; external.so boundaries retained','args':cmd,'listing_args':listing,'exit_code':rc,'elapsed_monotonic_seconds':time.monotonic()-start,'expected_tests':names,'actual_tests':actual,'failed':failed,'skipped':skipped,'unexpected':sorted(set(actual)-set(names)),'missing':sorted(set(names)-set(actual)),'forced_termination':forced,'ctest_pid':child.pid,'ctest_pid_gone':not Path('/proc/'+str(child.pid)).exists(),'parent_fd_before':before,'parent_fd_after':after,'actual_sources_stable_through_test':sources_stable,'libraries_stable_through_test':libraries_stable,'binary_stable_through_test':binary_stable,'environment':{k:env.get(k) for k in ['ASAN_OPTIONS','UBSAN_OPTIONS','LSAN_OPTIONS','LD_PRELOAD']}}
report['passed']=rc==0 and len(cases)==27 and set(actual)==set(names) and not failed and not skipped and not forced and before==after and sources_stable and libraries_stable and binary_stable
(out/'test-evidence.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2),flush=True)
raise SystemExit(0 if report['passed'] else 1)
from pathlib import Path
import ast,hashlib,json,subprocess,time,os,signal,xml.etree.ElementTree as ET
root=Path.cwd();out=root/'.cache/day34-real'/('restart-normal-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
script=root/'tests/lobby/ServiceRestartAcceptanceTest.py';defaults={}
for n in ast.walk(ast.parse(script.read_text())):
 if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='add_argument' and n.args and isinstance(n.args[0],ast.Constant):
  for k in n.keywords:
   if k.arg=='default' and isinstance(k.value,ast.Constant):defaults[n.args[0].value]=k.value.value
assert defaults['--battle-ticks']==6000 and defaults['--total-timeout']==540
inv=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True));test=next(t for t in inv['tests'] if t['name']=='ServiceRestartAcceptance');assert not any(flag in test['command'] for flag in ['--battle-ticks','--total-timeout']);(out/'registered-test.json').write_text(json.dumps(test,indent=2)+'\n')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def sources():
 names=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','services','shared','tests','tools','domain','CMakeLists.txt','.clang-format'],text=True)
 return {n:sha(root/n) for n in sorted(set(names.splitlines())) if (root/n).is_file()}
def binaries():
 return {n:sha(root/'build'/n) for n in ['services/auth/ArenaAuth','services/lobby/ArenaLobby','services/room/worker/ArenaRoom','services/gateway/app/ArenaServer','tests/shared/clock/libarena_test_clock.so','shared/generated/rpc.desc']}
before=sources();bin_before=binaries();(out/'source-before.json').write_text(json.dumps(before,indent=2)+'\n');(out/'binary-before.json').write_text(json.dumps(bin_before,indent=2)+'\n');start=time.monotonic();cmd=['ctest','--test-dir','build','-R','^ServiceRestartAcceptance$','--output-on-failure','--output-junit',str(out/'junit.xml')];(out/'command.json').write_text(json.dumps(cmd,indent=2)+'\n');print(json.dumps(dict(starting='ordinary90restart75windows6000ticks540s',out=str(out))),flush=True)
with (out/'ctest.log').open('w') as log:
 child=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);(out/'process.json').write_text(json.dumps(dict(pid=child.pid,boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),started_unix=time.time()),indent=2)+'\n')
 try:rc=child.wait(timeout=660)
 except subprocess.TimeoutExpired:
  os.killpg(child.pid,signal.SIGTERM)
  try:child.wait(timeout=20)
  except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
  rc=124
p=root/'build/tests/lobby/service-restart-report.json';report=json.loads(p.read_text()) if p.exists() else {}; (out/'report.json').write_text(json.dumps(report,indent=2)+'\n')
logs=Path(report.get('logs','/nonexistent'))
if logs.is_dir():
 for path in logs.rglob('*'):
  if path.is_file():copy=out/'logs'/path.relative_to(logs);copy.parent.mkdir(parents=True,exist_ok=True);copy.write_bytes(path.read_bytes())
rows=ET.parse(out/'junit.xml').getroot().findall('.//testcase') if (out/'junit.xml').exists() else [];after=sources();bin_after=binaries();totals=report.get('restart_totals',{});availability=report.get('availability',{});phases=report.get('final_phase_observations',[])
accepted=bool(rc==0 and len(rows)==1 and rows[0].attrib.get('name')=='ServiceRestartAcceptance' and rows[0].find('failure') is None and report.get('passed') and totals.get('planned')==totals.get('completed')==90 and totals.get('by_role')=={'auth':30,'lobby':30,'gateway':30} and len(report.get('fault_windows',[]))==75 and availability.get('planned_logical_operations')==1666 and availability.get('ratio',0)>=.999 and sum(1 for p in phases if p.get('phase')==5 and p.get('duration')==6000 and p.get('played')==6000)>=2 and not report.get('forced_kills') and not report.get('remaining_owned_processes') and report.get('parent_fd_baseline')==report.get('parent_fd_after_report_validation') and before==after and bin_before==bin_after)
evidence=dict(accepted=accepted,exit_code=rc,seconds=time.monotonic()-start,normal_defaults=defaults,registered_timeout=next(p['value'] for p in test['properties'] if p['name']=='TIMEOUT'),test_count=len(rows),source_stable=before==after,binaries_stable=bin_before==bin_after,restart_totals=totals,availability=availability,settlement=report.get('settlement'),token_renewals=report.get('token_renewals'),error=report.get('error'),remaining_pids=report.get('remaining_owned_processes'),forced_kills=report.get('forced_kills'),parent_fd_before=report.get('parent_fd_baseline'),parent_fd_after=report.get('parent_fd_after_report_validation'))
(out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');print(json.dumps(evidence,indent=2),flush=True);print(out/'evidence.json',flush=True);raise SystemExit(0 if accepted else 1)
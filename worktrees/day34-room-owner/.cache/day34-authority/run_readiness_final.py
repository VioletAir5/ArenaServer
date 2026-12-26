from pathlib import Path
import subprocess,json,time,hashlib,os,xml.etree.ElementTree as ET,shutil
root=Path.cwd();out=root/'.cache/day34-storage'/('final-readiness-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
runner=out/'pg_down_case.py'
runner.write_text(r'''import argparse,sys,json,time,os
from pathlib import Path
root=Path.cwd();sys.path[:0]=[str(root/'tests/runtime'),str(root)]
from ConfigDiscoveryIntegrationTest import Acceptance,add_arguments
parser=argparse.ArgumentParser();add_arguments(parser);args=parser.parse_args();args.through=None
for name,value in vars(args).items():
 if isinstance(value,Path):setattr(args,name,value.resolve())
test=Acceptance(args);report=test.report;report.update(diagnostic_scope_only=True,full_RuntimeConfigDiscovery_gate=False);status=1;pids=[]
try:
 test.setup();pids=[n.process.pid for n in test.nodes]+[c.process.pid for c in test.children.values() if c.process is not None];start=time.monotonic();details=test.postgres_outage_health_and_recovery();report['cases'].append(dict(name='postgres_outage_health_and_recovery_with_rpc_and_http',passed=True,elapsed=time.monotonic()-start,**details));report['passed']=True;status=0
except BaseException as error:report.update(passed=False,error_type=type(error).__name__,error=str(error))
finally:
 try:test.close()
 finally:
  report['cluster_cleaned']=not test.cluster.root.exists();report['owned_pids']=pids;report['remaining_owned_pids']=[pid for pid in pids if Path('/proc',str(pid)).exists()];report['parent_fd_final']=len(os.listdir('/proc/self/fd'));args.report.write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({'passed':report['passed'],'diagnostic_scope_only':True,'error':report.get('error'),'cases':report['cases'],'remaining_owned_pids':report['remaining_owned_pids'],'parent_fd':[report.get('parent_fd_baseline'),report['parent_fd_final']]}));sys.exit(status)
''')
sources=['services/storage/server.py','tests/storage/StorageRpcTest.py','tests/shared/runtime/ConfigTest.py','tests/runtime/ConfigDiscoveryIntegrationTest.py','services/gateway/app/main.cpp'];r={'source_before':{p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in sources},'steps':[]}
inventory=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True));command=next(t['command'] for t in inventory['tests'] if t['name']=='RuntimeConfigDiscovery');command[command.index(str(root/'tests/runtime/ConfigDiscoveryIntegrationTest.py'))]=str(runner);command[command.index('--report')+1]=str(out/'pg_down_report.json')
commands=[('pg_down_diagnostic',command,90),('StorageRpcAcceptance',['ctest','--test-dir','build','-R','^StorageRpcAcceptance$','--output-on-failure','--output-junit',str(out/'StorageRpcAcceptance.xml')],120)]
for name,cmd,timeout in commands:
 print(json.dumps({'start':name,'output':str(out.relative_to(root))}),flush=True);log=out/(name+'.log');start=time.monotonic()
 with log.open('w') as f:
  try:status=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=timeout,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'}).returncode
  except subprocess.TimeoutExpired:status='timeout'
 step={'name':name,'argv':cmd,'exit':status,'seconds':time.monotonic()-start};r['steps'].append(step);r['source_after']={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in sources};r['source_stable']=r['source_before']==r['source_after']
 if name=='StorageRpcAcceptance':
  step['junit_count']=int(ET.parse(out/'StorageRpcAcceptance.xml').getroot().attrib.get('tests',0))
  shutil.copyfile(root/'build/tests/storage/storage-rpc-report.json',out/'storage-rpc-report.json')
 (out/'evidence.json').write_text(json.dumps(r,indent=2));print(json.dumps(step),flush=True);print(log.read_text()[-6000:],flush=True)
 if status:raise SystemExit(1)
print(json.dumps({'passed':True,'evidence':str((out/'evidence.json').relative_to(root)),'source_stable':r['source_stable']}),flush=True)
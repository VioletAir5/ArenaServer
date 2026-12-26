import argparse,sys,json,time,os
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

from pathlib import Path
import argparse,hashlib,json,os,sys,time
sys.dont_write_bytecode=True
root=Path.cwd();sys.path.insert(0,str(root/'tests/storage'))
from PersistentGatewayTest import Acceptance,add_arguments,source_hashes
from ServiceStackFixture import health_http
p=argparse.ArgumentParser();add_arguments(p);args=p.parse_args()
for name,value in vars(args).items():
 if isinstance(value,Path):setattr(args,name,value.resolve())
t=Acceptance(args);t.report['scope']='cache-only single crash_recovery diagnostic; no ordinary acceptance claimed'
t.report['timeline']=[];before=source_hashes(root);binary_before={str(getattr(args,k)):hashlib.sha256(getattr(args,k).read_bytes()).hexdigest() for k in ('auth','lobby','gateway','room')};started=time.monotonic()
try:
 t.setup();t.report['current_case']='diagnostic_only_durable_lobby_unknown_ack_recovery'
 original_stop=t.stop_lobby
 def observed_stop(crash=False):
  pid=t.children['lobby'].process.pid if t.children['lobby'].process is not None else None
  result=original_stop(crash=crash)
  if crash:
   t.until(lambda:health_http(t.ports['gateway-health'],'/health/ready')[0]==503,'actual Gateway observes the selected Lobby down',3)
   t.report['timeline'].append(dict(event='after_real_SIGKILL_and_Gateway_503',at=time.monotonic(),old_lobby_pid=pid,
    gateway_ready_http=health_http(t.ports['gateway-health'],'/health/ready')[0]))
  return result
 t.stop_lobby=observed_stop
 child=t.children['lobby'];original_start=child.start
 def observed_start():
  original_start()
  t.report['timeline'].append(dict(event='new_Lobby_local_ready_returned',at=time.monotonic(),lobby_pid=child.process.pid,
   lobby_ready_http=health_http(t.ports['lobby-health'],'/health/ready')[0],
   gateway_ready_http=health_http(t.ports['gateway-health'],'/health/ready')[0]))
 child.start=observed_start
 details=t.crash_recovery();t.report.update(diagnostic_completed_without_reproducing=True,diagnostic_details=details)
except BaseException as error:
 trace=[];frame=error.__traceback__
 while frame is not None:
  trace.append(dict(file=Path(frame.tb_frame.f_code.co_filename).name,line=frame.tb_lineno,function=frame.tb_frame.f_code.co_name));frame=frame.tb_next
 t.report.update(diagnostic_completed_without_reproducing=False,diagnostic_error_type=type(error).__name__,
  diagnostic_error=str(error) if isinstance(error,(AssertionError,ConnectionError)) else 'diagnostic operation failed',failure_locations=trace)
finally:
 try:t.close()
 except Exception as error:t.report['cleanup_error']=type(error).__name__
t.report.update(passed=False,partial_debug_scope=True,source_unchanged=before==source_hashes(root),
 binaries_unchanged=binary_before=={str(getattr(args,k)):hashlib.sha256(getattr(args,k).read_bytes()).hexdigest() for k in ('auth','lobby','gateway','room')},
 elapsed_seconds=time.monotonic()-started,source_hashes=before,binary_hashes=binary_before)
output=json.dumps(t.report,indent=2);t.assert_no_secrets(output);args.report.write_text(output+'\n')
print(json.dumps({k:t.report.get(k) for k in ('scope','diagnostic_completed_without_reproducing','diagnostic_error_type','diagnostic_error',
 'timeline','failure_locations','source_unchanged','binaries_unchanged','parent_fd_baseline','parent_fd_final','cluster_cleaned','forced_kills','elapsed_seconds')},indent=2),flush=True)
from pathlib import Path
import sys,json,hashlib,secrets,time,os,traceback
D=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-first-real-public-profile')
a=json.loads((D/'active-materialization.json').read_text());old=json.loads(Path(a['spec']).read_text())
M=Path(old['fixture']['repository']);sys.path.insert(0,str(M/'tests/lobby'))
import PublicProcessFixture as mod
root=Path('/home/wzt/ArenaServer/.cache')/('d35-pgatt-'+secrets.token_hex(4))
R=D/('pg-attestation-'+time.strftime('%Y%m%d-%H%M%S'));R.mkdir(mode=0o700)
cfg=old['fixture'];cfg['root']=root;cfg['observation_environment']['ARENA_NORMAL_ACK_REPORT_DIR']=str(root/'reports')
for k in ['repository','build','python','pg_bin','pg_share','pg_lib']:cfg[k]=Path(cfg[k]) if cfg.get(k) is not None else None
E={'scope':'actualprivatePG only +sourcepinnedlauncherconfiguration; no6services/producer/workload/fault','root':str(root),'exceptions':[],'before_fd':len(list(Path('/proc/self/fd').iterdir()))}
def trace(frame,event,arg):
 if event=='exception' and frame.f_code.co_filename==str(M/'tests/lobby/PublicProcessFixture.py') and isinstance(arg[1],mod.FixtureError):
  row={'function':frame.f_code.co_name,'line':frame.f_lineno,'fixed_error':str(arg[1])}
  if frame.f_code.co_name=='_require_process_details':
   loc=frame.f_locals;actual=loc.get('actual',{});command=loc.get('command')
   row['actual_keys']=list(actual) if isinstance(actual,dict) else []
   if isinstance(actual,dict):
    row['actual_cwd_matches']=actual.get('cwd')==str(M)
    row['command_equal']=actual.get('command')==command
  E['exceptions'].append(row)
 return trace
f=None
try:
 sys.settrace(trace);f=mod.PublicProcessFixture(mod.FixtureConfig(**cfg));f.prepare()
 f._attest_live(f.postgres['identity'],f.postgres['details']['command'])
 E['attestation_pass']=True
except BaseException as ex:E['attestation_pass']=False;E['error_type']=type(ex).__name__
finally:
 if f is not None:
  try:f.close();E['close_returned']=True
  except BaseException as ex:E['close_returned']=False;E['close_error_type']=type(ex).__name__
  E['closed']=f.closed;E['cleanup_errors']=f.manifest.get('cleanup_errors')
 sys.settrace(None)
E['after_fd']=len(list(Path('/proc/self/fd').iterdir()))
(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
print(json.dumps({'path':str(R/'evidence.json'),'sha256':hashlib.sha256((R/'evidence.json').read_bytes()).hexdigest(),'evidence':E}),flush=True)

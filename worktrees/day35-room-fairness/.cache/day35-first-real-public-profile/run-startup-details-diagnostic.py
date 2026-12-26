from pathlib import Path
import sys,json,secrets,time,hashlib,os,signal
D=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-first-real-public-profile');a=json.loads((D/'active-materialization.json').read_text());spec=json.loads(Path(a['spec']).read_text());M=Path(spec['fixture']['repository']);sys.path.insert(0,str(M/'tests/lobby'));import PublicProcessFixture as fixture
cfg=spec['fixture'];root=Path('/home/wzt/ArenaServer/.cache')/('d35-startup-'+secrets.token_hex(4));cfg['root']=root;cfg['observation_environment']['ARENA_NORMAL_ACK_REPORT_DIR']=str(root/'reports')
for key in ['repository','build','python','pg_bin','pg_share','pg_lib']:cfg[key]=Path(cfg[key]) if cfg.get(key) is not None else None
R=D/('startup-details-'+time.strftime('%Y%m%d-%H%M%S'));R.mkdir(mode=0o700);E={'scope':'one normal private startup-only diagnostic; no cohort/load/fault','root':str(root),'details_checks':[]};f=None
class Observed(fixture.PublicProcessFixture):
 def _require_process_details(self,actual,command,*,cwd=None):
  expected_cwd=self.config.repository if cwd is None else cwd
  row={'expected_program':Path(command[0]).name,'expected_script':Path(command[1]).name if len(command)>1 else None,'argv_equal':actual['command']==tuple(command),'exe_equal':Path(actual['executable']).resolve()==Path(command[0]).resolve(),'cwd_equal':Path(actual['cwd']).resolve()==expected_cwd.resolve(),'actual_argc':len(actual['command']),'expected_argc':len(command),'actual_argv_sha256':hashlib.sha256(json.dumps(actual['command']).encode()).hexdigest(),'expected_argv_sha256':hashlib.sha256(json.dumps(tuple(command)).encode()).hexdigest()}
  if len(E['details_checks'])<32:E['details_checks'].append(row)
  return super()._require_process_details(actual,command,cwd=cwd)
try:
 f=Observed(fixture.FixtureConfig(**cfg));f.prepare();f.start();f.snapshot();E['startup_pass']=True
except BaseException as ex:
 E['failure_kind']=type(ex).__name__
 if isinstance(ex,fixture.FixtureError):E['fixed_error']=str(ex)
finally:
 if f is not None:
  try:f.close();E['fixture_closed']=f.closed
  except BaseException as ex:
   E['close_error_type']=type(ex).__name__;E['close_fixed_error']=str(ex) if isinstance(ex,fixture.FixtureError) else None;E['fixture_closed']=f.closed
   # Only a fully gone, group-verified no-start launcher may permit this
   # diagnostic's own still-live PostgreSQL to be normally stopped.
   nonpg=[owned for owned in f.owned if owned is not f.postgres]
   if not f.roles and all(owned['process'].poll() is not None and owned['identity'] is not None and not fixture.group_members(owned['identity']) for owned in nonpg) and f.postgres is not None:
    pg=f.postgres;pid=pg['process'].pid;actual=fixture.process_identity(pid);expected=pg['identity'];base=Path('/proc',str(pid));argv=(base/'cmdline').read_bytes().rstrip(b'\0').split(b'\0')
    assert (actual.birth,actual.group,actual.session)==(expected.birth,expected.group,expected.session) and (base/'exe').resolve()==(cfg['pg_bin']/'postgres').resolve() and (base/'cwd').resolve()==(root/'data').resolve() and b'-D' in argv and argv[argv.index(b'-D')+1].decode()==str(root/'data')
    f._signal(pg,signal.SIGTERM);E['manual_own_pg_rc']=pg['process'].wait(timeout=20);E['manual_own_pg_group_closed']=not fixture.group_members(expected)
 E['same_birth_remaining']=[]
 if f is not None:
  for owned in f.owned:
   ident=owned['identity']
   if ident is None:continue
   try:current=fixture.process_identity(ident.pid)
   except FileNotFoundError:continue
   if current.birth==ident.birth:E['same_birth_remaining'].append({'role':owned['role'],'pid':ident.pid})
(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n');print(json.dumps({'path':str(R/'evidence.json'),'sha256':hashlib.sha256((R/'evidence.json').read_bytes()).hexdigest(),'evidence':E}),flush=True);assert not E['same_birth_remaining']

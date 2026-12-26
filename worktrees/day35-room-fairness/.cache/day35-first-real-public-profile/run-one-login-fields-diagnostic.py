from pathlib import Path
import sys,json,secrets,time,struct,hashlib
D=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-first-real-public-profile')
a=json.loads((D/'active-materialization.json').read_text());spec=json.loads(Path(a['spec']).read_text());M=Path(spec['fixture']['repository']);sys.path.insert(0,str(M/'tests/lobby'))
import PublicProcessFixture as fixture
import PublicCohort as cohort
cfg=spec['fixture'];root=Path('/home/wzt/ArenaServer/.cache')/('d35-login-'+secrets.token_hex(4));cfg['root']=root;cfg['observation_environment']['ARENA_NORMAL_ACK_REPORT_DIR']=str(root/'reports')
for k in ['repository','build','python','pg_bin','pg_share','pg_lib']:cfg[k]=Path(cfg[k]) if cfg.get(k) is not None else None
R=D/('one-login-'+time.strftime('%Y%m%d-%H%M%S'));R.mkdir()
E={'scope':'one actualpubliclogin diagnostic only, not2002cohort/measurement','root':str(root)};peers=[];f=None
real_connect=cohort.socket.create_connection
class Watch:
 def __init__(self,s):self.s=s;self.prefix=bytearray()
 def __getattr__(self,k):return getattr(self.s,k)
 def recv(self,n):
  p=self.s.recv(n)
  if len(self.prefix)<15:
   self.prefix.extend(p[:15-len(self.prefix)])
   if len(self.prefix)==15:E['actual_public_prefix']=list(struct.unpack('!IIHIB',self.prefix))
  return p
class Peer(cohort.PublicPeer):
 def rpc(self,*args,**kwargs):
  raw=super().rpc(*args,**kwargs)
  if args[0]==10:
   fields=cohort.parse(raw)
   E['login_numeric_fields']={str(k):[v if isinstance(v,int) else {'bytes':len(v)} for v in values] for k,values in fields.items()}
  return raw
def factory(port,register):
 p=Peer(port,register,connect=lambda *args,**kwargs:Watch(real_connect(*args,**kwargs)));peers.append(p);return p
try:
 f=fixture.PublicProcessFixture(fixture.FixtureConfig(**cfg));f.prepare();f.start()
 c=cohort.PublicCohort(f.seed,cfg['ports']['gateway'],peer_factory=factory,workers=4)
 p=c._login(0);E['login_pass']=True;E['player']=p.player;E['session_nonzero']=p.session>0
except BaseException as ex:
 E['error_type']=type(ex).__name__
 if isinstance(ex,cohort.CohortError):E['fixed_error']=str(ex)
finally:
 for p in peers:p.close()
 if f is not None:
  try:f.close();E['fixture_closed']=f.closed
  except BaseException as ex:E['close_error_type']=type(ex).__name__;E['fixture_closed']=f.closed
(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
print(json.dumps({'path':str(R/'evidence.json'),'sha256':hashlib.sha256((R/'evidence.json').read_bytes()).hexdigest(),'evidence':E}))

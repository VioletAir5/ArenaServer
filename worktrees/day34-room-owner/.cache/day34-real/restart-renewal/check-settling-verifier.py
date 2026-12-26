from pathlib import Path
from types import SimpleNamespace
import copy,hashlib,json,sys,threading
root=Path.cwd();sys.dont_write_bytecode=True;sys.path.insert(0,str(root/'tests/lobby'))
from ServiceRestartAcceptanceTest import Acceptance,InvariantFailure,Player
path=root/'.cache/day34-real/restart-renewal/settling-accept-20261104-121214/report.json';report=json.loads(path.read_text())
def prepare(value):
 value=copy.deepcopy(value)
 value['snapshot']['players']={int(k):v for k,v in value['snapshot']['players'].items()}
 value['members']={int(k):v for k,v in value['members'].items()}
 return value
pending=prepare(report['diagnostic_boundary']['phase4'][0]);finished=prepare(report['diagnostic_boundary']['first_finished'])
floor={42:1,43:1}
def checker():
 t=Acceptance.__new__(Acceptance);t.args=SimpleNamespace(battle_ticks=80);t.lock=threading.Lock();t.report={}
 t.phase='settlement';t.match=pending['match'];t.room=pending['snapshot']['room'];t.incarnation=pending['snapshot']['incarnation'];t.frozen_terminal=None
 t.players={name:Player(name,identity,websocket,session=pending['snapshot']['players'][identity]['session'],
   membership=pending['snapshot']['players'][identity]['epoch'],acknowledged=1,issued=1)
  for name,identity,websocket in (('alice',42,False),('bob',43,True))}
 return t
cases=[]
t=checker();t.verify_world(pending,floor,settling=True);t.verify_world(finished,floor,final=True)
cases.append(dict(name='actual pending then actual durable Finished',accepted=True))
t=checker();t.verify_world(finished,floor,final=True);cases.append(dict(name='actual Finished without an observed pending poll',accepted=True))
def reject(name,transform,*,final=False,freeze=False):
 t=checker()
 if freeze:t.verify_world(pending,floor,settling=True)
 value=copy.deepcopy(finished if final else pending);transform(value)
 try:t.verify_world(value,floor,final=final,settling=not final)
 except InvariantFailure as e:cases.append(dict(name=name,rejected=True,error=str(e)))
 else:raise AssertionError('verifier accepted invalid '+name)
reject('pending prematurely publishes external result',lambda s:s.update(settlement=copy.deepcopy(finished['settlement'])))
reject('pending duration incomplete',lambda s:s.update(played=79))
reject('acknowledged input disappears',lambda s:s['snapshot']['players'][42].update(seq=0))
reject('Finished lacks public result',lambda s:s.pop('settlement'),final=True)
reject('Finished aborted instead of Completed',lambda s:s['settlement'].update(reason=2),final=True)
reject('Finished duration incomplete',lambda s:s.update(played=79),final=True)
def drift_checksum(s):
 s['snapshot']['checksum']+=1;s['settlement']['checksum']+=1
reject('internally consistent Finished changes frozen checksum',drift_checksum,final=True,freeze=True)
def drift_tick(s):
 s['snapshot']['tick']+=1;s['settlement']['tick']+=1
reject('internally consistent Finished changes frozen tick',drift_tick,final=True,freeze=True)
p=root/'.cache/day34-real/restart-renewal/settling-verifier-checks.json'
p.write_text(json.dumps(dict(scope='offline acceptance-verifier checks using real recorded boundary payloads and explicit corruptions; no service acceptance claimed',
 actual_report_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),source_sha256=hashlib.sha256((root/'tests/lobby/ServiceRestartAcceptanceTest.py').read_bytes()).hexdigest(),cases=cases,passed=True),indent=2)+'\n')
print(json.dumps(dict(passed=True,positive=2,negative=len(cases)-2,output=str(p))))
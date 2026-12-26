from pathlib import Path
p=Path('.cache/day34-real/restart-renewal/short-settling.py');s=p.read_text()
s=s.replace(' lock.rollback();lock.close();lock=None\n t.settlement()', ''' lock.rollback();lock.close();lock=None
 end=min(t.global_deadline,time.monotonic()+15)
 while time.monotonic()<end:
  p=t.players['alice'];visible=t.business(p,'final/status/alice','room.status',end,lambda peer:peer.status())
  require(visible['phase'] in (4,5),'settlement state regressed after receipt lock release')
  require({k:visible['snapshot'][k] for k in frozen}==frozen,'receipt lock release changed frozen image')
  if visible['phase']==5:
   t.report['diagnostic_boundary']['first_finished']=visible
   break
  require('settlement' not in visible,'pending external result was published early')
  time.sleep(.02)
 else:raise InvariantFailure('lock release did not produce an external durable completion')
 t.settlement()''',1)
p.write_text(s)
print('diagnostic observes real Finished after release before invoking existing final verification; original helper unchanged')
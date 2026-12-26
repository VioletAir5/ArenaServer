#!/usr/bin/env python3
"""Short diagnostic only: real six-process TOKEN handoff, never the 90-restart gate."""
from pathlib import Path
import argparse, hashlib, json, os, sys, time
sys.dont_write_bytecode=True
root=Path.cwd();sys.path.insert(0,str(root/'tests/lobby'))
from ServiceRestartAcceptanceTest import Acceptance, InvariantFailure, require
parser=argparse.ArgumentParser()
for name in ('descriptor','auth','lobby','gateway','pg-bin','report'):
 parser.add_argument('--'+name,type=Path,required=True)
for name in ('room','pg-share','pg-lib'):
 parser.add_argument('--'+name,type=Path)
parser.add_argument('--repository-root',type=Path,default=root)
parser.add_argument('--battle-ticks',type=int,default=6000)
parser.add_argument('--grace-ms',type=int,default=120000)
parser.add_argument('--window-timeout',type=float,default=60)
parser.add_argument('--final-timeout',type=float,default=450)
parser.add_argument('--total-timeout',type=float,default=540)
a=parser.parse_args();a.report.parent.mkdir(parents=True,exist_ok=True)
paths=[root/'tests/lobby/ServiceRestartAcceptanceTest.py',root/'tests/lobby/ServiceStackFixture.py']
paths.extend(Path(getattr(a,name)) for name in ('auth','lobby','gateway','room'))
def manifest():return {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
before=manifest();t=Acceptance(a);error=None;checks=[];start=time.monotonic()
try:
 t.setup();pids=t.sample('short-renewal-ready')
 require(len(pids)==len(set(pids.values()))==6,'diagnostic did not start six actual roles')
 t.initial_resources=t.resources('short-renewal-ready');t.baseline()
 require(all(t.logical[f'baseline/{kind}/{name}']['status']=='succeeded'
  for kind in ('login','join','assigned','ready','input') for name in ('alice','bob')),'baseline contracts not complete')
 for player in t.players.values():
  logical=f'final/status/{player.name}';prior=player.grant.copy();prior_peer=player.peer
  prior_port=prior_peer.socket.getsockname()[1];floor=t.ack_floor();old_expiry=player.credential_expiry
  positive=t.credential_expiry(prior)
  # Reject actual issuer output under the wrong key and altered identity. No credentials enter the report.
  invalid=0
  old_key=t.signer_key
  try:
   t.signer_key='wrong-key-for-negative-diagnostic'
   try:t.credential_expiry(prior)
   except InvariantFailure:invalid+=1
  finally:t.signer_key=old_key
  try:t.credential_expiry(dict(prior,player=999))
  except InvariantFailure:invalid+=1
  require(invalid==2 and positive==old_expiry,'credential verifier diagnostic accepted a negative')
  end=min(t.global_deadline,time.monotonic()+15)
  t.renew_due(player,logical,end,forced=True)
  require(player.peer is not prior_peer and prior_peer.closed and player.peer.ws==prior_peer.ws,
   'TOKEN handoff reused the old physical transport')
  state=t.status(player,logical,end);t.verify_world(state,floor)
  projected=t.business(player,logical,'session.state',end,lambda peer:peer.query())
  require(projected['session']==prior['session']==player.session and projected['room']==t.room and
   projected['player']==player.identity and set(projected['members'])=={42,43},'renewal projection binding changed')
  require(player.grant['epoch']>prior['epoch'] and player.credential_expiry>=old_expiry,
   'renewal failed to rotate transport epoch')
  checks.append(dict(player=player.identity,websocket=player.websocket,logical_session_preserved=True,
   original_epoch=prior['epoch'],renewed_epoch=player.grant['epoch'],previous_local_port=prior_port,
   renewed_local_port=player.peer.socket.getsockname()[1],physical_transport_replaced=True,
   membership_and_room_verified=True,acknowledged_sequences=floor,credential_negative_checks=invalid))
 require(len(t.report['token_renewals'])==2 and all(x['status']=='succeeded' for x in t.report['token_renewals']),
  'missing completed real TOKEN renewal')
 t.report.update(diagnostic_checks=checks,diagnostic_passed=True)
except BaseException as e:
 error=type(e).__name__;t.report.update(diagnostic_passed=False,diagnostic_error_type=error,
  diagnostic_error=str(e) if isinstance(e,InvariantFailure) else 'process/transport diagnostic failed')
finally:
 t.close()
try:t.finish_report()
except Exception as e:
 error=type(e).__name__;t.report.update(diagnostic_passed=False,diagnostic_report_error=error)
t.report.update(passed=False,scope='short diagnostic only; no fault windows or 90-restart acceptance performed',
 sources_and_binaries_unchanged=before==manifest(),diagnostic_elapsed_seconds=time.monotonic()-start)
t.report['diagnostic_passed']=bool(t.report.get('diagnostic_passed') and before==manifest() and
 not t.report.get('cleanup_errors') and not t.report.get('service_cleanup_errors') and
 not t.report['forced_kills'] and not t.report['sanitizer_diagnostics'] and
 not t.report['remaining_owned_processes'] and t.report['parent_fd_final']==t.report['parent_fd_baseline'])
output=json.dumps(t.report,indent=2);t.assert_no_secrets(output);a.report.write_text(output+'\n')
print(json.dumps({key:t.report.get(key) for key in ('scope','diagnostic_passed','diagnostic_error_type','diagnostic_error',
 'diagnostic_elapsed_seconds','sources_and_binaries_unchanged','token_renewals','diagnostic_checks','forced_kills',
 'parent_fd_baseline','parent_fd_final','remaining_owned_processes')}),flush=True)
raise SystemExit(0 if t.report['diagnostic_passed'] else 1)
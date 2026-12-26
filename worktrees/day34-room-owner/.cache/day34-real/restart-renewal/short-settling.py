#!/usr/bin/env python3
"""Diagnostic only: real PostgreSQL receipt lock exposes the public Settling boundary."""
from pathlib import Path
import argparse,hashlib,json,os,sys,time
sys.dont_write_bytecode=True
root=Path.cwd();sys.path.insert(0,str(root/'tests/lobby'))
from ServiceRestartAcceptanceTest import Acceptance,InvariantFailure,require
parser=argparse.ArgumentParser()
for name in ('descriptor','auth','lobby','gateway','pg-bin','report'):
 parser.add_argument('--'+name,type=Path,required=True)
for name in ('room','pg-share','pg-lib'):parser.add_argument('--'+name,type=Path)
parser.add_argument('--repository-root',type=Path,default=root)
parser.add_argument('--battle-ticks',type=int,default=80)
parser.add_argument('--grace-ms',type=int,default=120000)
parser.add_argument('--window-timeout',type=float,default=60)
parser.add_argument('--final-timeout',type=float,default=450)
parser.add_argument('--total-timeout',type=float,default=540)
parser.add_argument('--expected-phase4',choices=('reject','accept'),required=True)
a=parser.parse_args();a.report.parent.mkdir(parents=True,exist_ok=True)
paths=[root/'tests/lobby/ServiceRestartAcceptanceTest.py',root/'tests/lobby/ServiceStackFixture.py']
paths.extend(Path(getattr(a,name)) for name in ('auth','lobby','gateway','room'))
def manifest():return {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
before=manifest();t=Acceptance(a);lock=None;start=time.monotonic()
try:
 t.setup();t.initial_resources=t.resources('short-settling-ready')
 import psycopg
 lock=psycopg.connect(host=str(t.cluster.socket),port=5432,dbname=t.database,user='arena_test',connect_timeout=1)
 lock.execute('LOCK TABLE arena.settlement IN ACCESS EXCLUSIVE MODE')
 t.baseline();t.phase='settlement'
 until=min(t.global_deadline,time.monotonic()+12);states=[]
 while time.monotonic()<until:
  p=t.players['alice'];state=t.business(p,'final/status/alice','room.status',until,lambda peer:peer.status())
  if state['phase']==4:states.append(state);break
  require(state['phase']==3,'receipt lock failed to keep result uncommitted')
  time.sleep(.02)
 require(len(states)==1,'did not observe real Settling while receipt lock was held')
 p=t.players['bob'];states.append(t.business(p,'final/status/bob','room.status',until,lambda peer:peer.status()))
 require(all(s['phase']==4 and s['played']==s['duration']==80 and 'settlement' not in s for s in states),
  'public Settling contract did not hide the pending external result')
 frozen={k:states[0]['snapshot'][k] for k in ('room','incarnation','tick','checksum')}
 require(all({k:s['snapshot'][k] for k in frozen}==frozen for s in states),'players observed different frozen cutoffs')
 require(not t.query("SELECT match_id FROM arena.game_match WHERE match_id=%s AND state='completed'",(t.match,)),
  'public pending result already had a PostgreSQL completed fact')
 checks=[]
 for state in states:
  try:t.verify_world(state,t.ack_floor(),settling=True);outcome='accept'
  except InvariantFailure as e:
   require(str(e)=='terminal room has an early abort or inconsistent frozen result','unexpected verifier rejection')
   outcome='reject'
  checks.append(outcome)
 require(checks==[a.expected_phase4]*2,'verifier did not show the expected RED/GREEN behavior')
 t.report['diagnostic_boundary']=dict(phase4=states,verifier_outcomes=checks,receipt_table_exclusive_lock_held=True,
  no_completed_match_visible=True,frozen=frozen,lock_release_at=time.monotonic())
 lock.rollback();lock.close();lock=None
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
 t.settlement()
 result=t.report['settlement']
 require(result['final_tick']==frozen['tick'] and int(result['checksum'])==frozen['checksum'],
  'external commit changed the frozen tick/checksum')
 t.final_resources();t.report['diagnostic_passed']=True
except BaseException as e:
 t.report.update(diagnostic_passed=False,diagnostic_error_type=type(e).__name__,
  diagnostic_error=str(e) if isinstance(e,InvariantFailure) else 'process/transport diagnostic failed')
finally:
 if lock is not None:lock.rollback();lock.close()
 t.close()
try:t.finish_report()
except Exception as e:t.report.update(diagnostic_passed=False,diagnostic_report_error=type(e).__name__)
t.report.update(passed=False,scope='short real PostgreSQL lock/release diagnostic only; 80 ticks is not the formal 6000-tick/90-restart gate',
 expected_phase4=a.expected_phase4,sources_and_binaries_unchanged=before==manifest(),elapsed_seconds=time.monotonic()-start)
t.report['diagnostic_passed']=bool(t.report.get('diagnostic_passed') and before==manifest() and
 not t.report.get('cleanup_errors') and not t.report.get('service_cleanup_errors') and
 not t.report['forced_kills'] and not t.report['sanitizer_diagnostics'] and
 not t.report['remaining_owned_processes'] and t.report['parent_fd_final']==t.report['parent_fd_baseline'])
output=json.dumps(t.report,indent=2);t.assert_no_secrets(output);a.report.write_text(output+'\n')
print(json.dumps({key:t.report.get(key) for key in ('scope','diagnostic_passed','diagnostic_error_type','diagnostic_error',
 'expected_phase4','settlement','elapsed_seconds','sources_and_binaries_unchanged','forced_kills',
 'parent_fd_baseline','parent_fd_final','remaining_owned_processes')}),flush=True)
raise SystemExit(0 if t.report['diagnostic_passed'] else 1)
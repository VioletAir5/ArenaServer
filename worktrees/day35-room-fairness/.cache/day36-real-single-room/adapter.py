#!/usr/bin/env python3
"""Real production six-process single Room SIGKILL adapter. NOT full Day36.
One private PG and real public bots; no manual role restart, simulated ready,
or injected clock. Run only in Root's explicitly granted serial window.
"""
import argparse, asyncio, hashlib, json, os, secrets, signal, socket, subprocess, sys, threading, time
from collections import deque
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT/'tests/lobby', ROOT/'tests/auth', ROOT/'tests/storage',
               ROOT/'tests/room', ROOT/'tests/match', ROOT/'tests/gateway/net'):
    sys.path.insert(0,str(folder))
from SupervisedProcessIntegrationTest import Acceptance as Supervised, ROLES, SERVICES, trace_locations
from PersistentGatewayTest import StorageAckProxy
from ServiceRestartAcceptanceTest import ObservedBot, TransientFailure, Acceptance as RestartReference
from OnlinePresenceIntegrationTest import scalar
from shared.runtime.rpc import Client, RpcError

class GateFailure(Exception):
    """Safe fixed diagnostic, never a request, token, or SQL parameter."""

def need(ok, message):
    if not ok: raise GateFailure(message)

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def birth(pid):
    text=Path('/proc',str(pid),'stat').read_text(); f=text[text.rfind(')')+2:].split()
    return dict(pid=pid,ppid=int(f[1]),pgid=int(f[2]),session=int(f[3]),start_ticks=int(f[19]))

def provenance(args):
    e=json.loads(args.build_evidence.read_text())
    need(e.get('status')=='BUILT_NOT_RUN' and e.get('build_exit')==0 and e.get('build_pid_gone') is True
         and e.get('sources_stable') is True and e.get('clean_after') is True,'build not successful/terminal')
    head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    need(head==e['source_commit']==e['head_after'],'build/source commit mismatch')
    need(not subprocess.check_output(['git','status','--porcelain'],cwd=ROOT,text=True).strip(),'source not clean')
    sources=e['sources_after']; need(sources==e['sources_before'] and bool(sources),'build sources differ')
    need(all(sha(ROOT/k)==v for k,v in sources.items()),'build source hashes changed')
    products=e['products']; names={'services/auth/ArenaAuth','services/lobby/ArenaLobby',
        'services/gateway/app/ArenaServer','services/room/worker/ArenaRoom'}
    need(set(products)==names and Path(e['argv'][2]).resolve()==args.build_dir,'build product inventory mismatch')
    for name,item in products.items():
        p=args.build_dir/name
        need(p.is_file() and p.read_bytes()[:4]==b'\x7fELF' and sha(p)==item['sha256']
             and p.stat().st_size==item['bytes'],'real ELF hash/size mismatch')
    descriptor=args.build_dir/'shared/generated/rpc.desc'
    need(sha(descriptor)==args.descriptor_sha256,'descriptor hash differs from approved pin')
    need(not os.environ.get('LD_PRELOAD') and not os.environ.get('LD_AUDIT') and
         not any(k.startswith('ARENA_TEST_CLOCK') for k in os.environ),'clock/preload forbidden')
    return dict(head=head,sources=sources,products=products,descriptor_sha256=sha(descriptor),
                build_evidence=str(args.build_evidence),build_evidence_sha256=sha(args.build_evidence),
                storage_source_sha256=sha(ROOT/'services/storage/server.py'),
                python_executable=sys.executable,python_binary_sha256=sha(sys.executable),python_prefix=sys.prefix)

class CaptureProxy(StorageAckProxy):
    """Bounded native frames unchanged; one successful Room execute payload in memory."""
    def __init__(self,test,target):
        self.latest=None
        super().__init__(test,target)
    def _serve(self,peer):
        upstream=None
        try:
            peer.settimeout(2); request=self.frame(peer)
            envelope=self.test.protocol.Request.FromString(request[4:])
            upstream=socket.create_connection(('127.0.0.1',self.target),timeout=2)
            with self.lock: self.connections.add(upstream)
            upstream.sendall(request); response=self.frame(upstream)
            reply=self.test.protocol.Response.FromString(response[4:])
            if envelope.method=='room.execute' and reply.status==0:
                payload=bytes(envelope.payload)  # never retain RPC service_token
                value=self.test.protocol.message('arena.room.ExecuteRequest').FromString(payload)
                captured=dict(payload=payload,observed_at_ns=time.monotonic_ns(),room=value.base.room_id,
                    incarnation=value.base.incarnation,owner=value.worker_id,owner_epoch=value.owner_epoch,
                    source_status=0,request_sha256=hashlib.sha256(payload).hexdigest())
                with self.lock: self.latest=captured
            peer.sendall(response)
        except (OSError,EOFError): pass
        except Exception as error:
            with self.lock: self.test.report.setdefault('proxy_errors',[]).append(type(error).__name__)
        finally:
            for connection in (peer,upstream):
                if connection is not None:
                    with self.lock: self.connections.discard(connection)
                    connection.close()
            with self.lock: self.workers.discard(threading.current_thread())

class SingleRoom(Supervised):
    def __init__(self,args):
        super().__init__(args)
        self.operations_token=secrets.token_hex(32); self.secrets+=(self.operations_token,)
        self.proxies={}; self.deadline=time.monotonic()+args.total_timeout; self.rpc_serial=0
        self.report.update(scope='real production supervisor single Room SIGKILL managed match',
            full_day36_acceptance=False,random100_executed=0,attempts=[],private_rpc=[],
            route_observations=[],token_renewals=[],proxy_errors=[],clock_injected=False,
            parent_thread_baseline=len(os.listdir('/proc/self/task')))
    def environment(self):
        e=super().environment()
        e.update(ARENA_OPERATIONS_TOKEN=self.operations_token,ARENA_BATTLE_TICKS='400',
                 ARENA_READY_TIMEOUT_TICKS='600',ARENA_DISCONNECT_GRACE_MS='120000',ARENA_TRANSPORT_LEASE_MS='1000')
        return e
    def query(self,statement,values=()):
        import psycopg
        with psycopg.connect(host=str(self.cluster.socket),port=5432,dbname=self.database,user='arena_test',
            connect_timeout=1,autocommit=True,options='-c statement_timeout=1000 -c lock_timeout=1000') as connection:
            cursor=connection.execute(statement,values or None)
            return cursor.fetchall() if cursor.description else []
    def connect(self,websocket=False):
        peer=ObservedBot(self,websocket,min(self.deadline,time.monotonic()+15)); self.peers.append(peer); return peer
    def wait(self,name,deadline,action):
        deadline=min(deadline,self.deadline)
        while time.monotonic()<deadline:
            need(self.supervisor is None or self.supervisor.poll() is None,'supervisor exited unexpectedly')
            for peer in self.peers: peer.deadline=deadline
            row=dict(operation=name,started_ns=time.monotonic_ns(),outcome='attempt')
            try:
                value=action(); row['outcome']='success' if value else 'not_yet'
                if value:
                    need(time.monotonic()<=deadline,'operation returned after absolute deadline'); return value
            except TransientFailure as error: row.update(outcome='retryable_public',kind=type(error).__name__)
            except RpcError as error:
                row.update(outcome='private_rpc_error',status=error.status)
                if error.status not in (3,4,5,6): raise
            except (OSError,EOFError,TimeoutError) as error: row.update(outcome='transport_error',kind=type(error).__name__)
            finally:
                row['finished_ns']=time.monotonic_ns(); self.report['attempts'].append(row)
            time.sleep(min(.02,max(0,deadline-time.monotonic())))
        raise GateFailure('absolute deadline exhausted: '+name)
    def call(self,method,request,reply_type,*,port=None,caller='operations',token=None,target='lobby',deadline=None):
        remaining=min(.5,min(self.deadline,deadline or self.deadline)-time.monotonic())
        need(remaining>0,'RPC after deadline'); self.rpc_serial+=1
        row=dict(method=method,caller=caller,target=target,started_ns=time.monotonic_ns())
        async def invoke():
            client=Client(self.protocol,'127.0.0.1',port or self.ports['lobby'],max_inflight=1,
                caller_service=caller,target_service=target,service_token=token if token is not None else self.operations_token)
            try:
                raw=request if isinstance(request,bytes) else request.SerializeToString()
                raw=await client.call(method,raw,timeout=remaining,correlation_id='day36-single-'+str(self.rpc_serial))
                return self.protocol.message(reply_type).FromString(raw)
            finally: need(client.inflight==0,'private RPC loan retained')
        try:
            value=asyncio.run(invoke()); row['status']=0; return value
        except RpcError as error: row['status']=error.status; raise
        finally:
            row['finished_ns']=time.monotonic_ns(); self.report['private_rpc'].append(row)
    def route(self,deadline=None):
        request=self.protocol.message('arena.lobby.MigrationStatusRequest')(version=1,room_id=self.room,incarnation=self.incarnation)
        value=self.call('room.migration.status',request,'arena.lobby.MigrationReply',deadline=deadline)
        need(value.room_id==self.room and value.incarnation==self.incarnation and value.owner_epoch>0
             and value.committed_revision>0,'invalid real canonical route status')
        self.report['route_observations'].append(dict(observed_ns=time.monotonic_ns(),room=self.room,
            incarnation=self.incarnation,owner=value.owner,owner_epoch=value.owner_epoch,
            revision=value.committed_revision,tick=value.physical_tick,checksum=str(value.checksum)))
        return value
    def start_supervisor(self):
        self.logs.mkdir(mode=0o700,parents=True,exist_ok=True)
        for role in self.room_roles: self.proxies[role]=CaptureProxy(self,self.ports[role])
        config=dict(version='1',desiredReady=True,drainGraceMs=5000,nodes=[dict(service=r,nodeId=r,
            host='127.0.0.1',port=self.ports[r],ready=True) for r in SERVICES]+[dict(service='room',
            nodeId=r,host='127.0.0.1',port=self.proxies[r].port,ready=True) for r in self.room_roles])
        runtime=self.cluster.root/'lobby-observed-runtime.json'; runtime.write_text(json.dumps(config))
        self.stdout=self.logs/'launcher.jsonl'; e=self.environment()
        e.update(ARENA_LOBBY_TOKEN=self.lobby_token,ARENA_AUTH_TOKEN=self.auth_token,
            ARENA_STORAGE_AUTH_TOKEN=self.storage_token,ARENA_STORAGE_LOBBY_TOKEN=self.other_token,
            ARENA_JWT_KEY=self.signer_key,ARENA_ROOM_TOKEN=self.room_token)
        cmd=[sys.executable,str(ROOT/'tools/runtime/RunServices.py'),'--repo-root',str(ROOT),'--build-dir',
            str(self.build),'--python',sys.executable,'--descriptor',str(self.args.descriptor),'--state-dir',
            str(self.cluster.root/'supervised-state'),'--log-dir',str(self.logs),'--startup-timeout','15',
            '--stop-timeout','10','--probe-timeout','.25','--restart-attempts','2','--restart-backoff-base','.05',
            '--restart-backoff-max','.2','--room-bin',str(self.args.room),'--lobby-runtime-config',str(runtime)]
        for r in self.room_roles:
            cmd+=['--room-node',r+':'+str(self.ports[r]),'--room-health-port',r+':'+str(self.ports[r+'-health'])]
        for r in SERVICES: cmd+=['--'+r+'-port',str(self.ports[r]),'--'+r+'-health-port',str(self.ports[r+'-health'])]
        cmd+=['--gateway-ws-port',str(self.ports['gateway-ws'])]
        with self.stdout.open('x') as output:
            self.supervisor=subprocess.Popen(cmd,cwd=ROOT,env=e,stdin=subprocess.DEVNULL,stdout=output,
                stderr=output,close_fds=True,start_new_session=True)
        self.report['supervisor_argv']=cmd
        self.until(lambda:any(r.get('event')=='stack_ready' for r in self.rows()),'real readiness',65)
        need([r['role'] for r in self.lifecycle_starts()]==list(ROLES),'initial service order mismatch')
    def inventory(self):
        return {str(p)+':'+str(i):int(q) for p,i,q in self.query(
            'SELECT player_id,item_id,quantity FROM arena.inventory ORDER BY player_id,item_id')}

    def baseline(self):
        self.alice,self.bob=self.connect(),self.connect(True)
        self.grants={42:self.grant(self.alice),43:self.grant(self.bob,account=b'bob')}
        expiries={p:RestartReference.credential_expiry(self,g) for p,g in self.grants.items()}
        need(min(expiries.values())-time.time()>120,'fresh credentials do not cover single fault')
        self.report['credential_policy']=dict(lifetime_seconds=300,renewal_threshold_seconds=60,
            minimum_remaining_before_kill_seconds=120,renewal_not_due_for_single_slice=True,
            long_run_renew_due_adapter_pending=True)
        self.inventory_before=self.inventory()
        a=self.alice.match_join(101); b=self.bob.match_join(201); self.tickets={42:scalar(a,2),43:scalar(b,2)}
        def assigned():
            value=self.alice.match_status(self.tickets[42])
            if scalar(value,4)!=3 or not scalar(value,13): return False
            self.match,self.room=scalar(value,9),scalar(value,13); return True
        self.wait('match_assignment',time.monotonic()+10,assigned)
        state=self.alice.status(); self.incarnation=state['snapshot']['incarnation']
        need(state['match']==self.match and set(state['snapshot']['players'])=={42,43},'managed cohort mismatch')
        self.alice.ready(state,42); self.bob.ready(state,43)
        state=self.wait('playing',time.monotonic()+5,
            lambda:(value if (value:=self.alice.status())['phase']==3 else None))
        for peer,player,dx in [(self.alice,42,1),(self.bob,43,-1)]:
            snapshot,status=peer.control(state['snapshot'],player,1,dx,0)
            need(status==1,'baseline input not acknowledged')
        self.report['managed_baseline']=dict(match=self.match,room=self.room,incarnation=self.incarnation,
            sessions={str(p):g['session'] for p,g in self.grants.items()},tickets=self.tickets,inventory=self.inventory_before)

    def single_fault(self):
        old=self.route(); victim=old.owner.split(':',1)[0]
        need(victim in self.room_roles,'canonical owner not a configured Room node'); proxy=self.proxies[victim]
        def captured():
            with proxy.lock: found=proxy.latest
            return found if found and (found['room'],found['incarnation'],found['owner'],found['owner_epoch'])==(
                self.room,self.incarnation,old.owner,old.owner_epoch) else None
        capture=self.wait('real_successful_execute_capture',time.monotonic()+3,captured)
        old_request=bytes(capture['payload'])
        positive=self.call('room.execute',old_request,'arena.room.ExecuteReply',port=self.ports[victim],
            caller='lobby',token=self.room_token,target='room')
        need(positive.worker_id==old.owner and positive.owner_epoch==old.owner_epoch,'positive old-route control mismatch')
        state=self.alice.status(); before=state['snapshot']
        need(state['phase']==3 and state['duration']-state['played']>=220,'insufficient Playing interval before kill')
        pids=self.sample('live_before_room_kill'); live={r:birth(pid) for r,pid in pids.items()}; record=live[victim]
        need(record['ppid']==self.supervisor.pid,'victim not supervisor-owned')
        need(hasattr(os,'pidfd_open') and hasattr(signal,'pidfd_send_signal'),'PID-safe signalling unavailable')
        pidfd=os.pidfd_open(record['pid'])
        try:
            need(birth(record['pid'])==record,'victim identity changed before kill')
            t0_ns=time.monotonic_ns(); t0=t0_ns/1e9
            signal.pidfd_send_signal(pidfd,signal.SIGKILL)
        finally: os.close(pidfd)
        fault=dict(victim=victim,t0_ns=t0_ns,live_before=live,old_owner=old.owner,old_epoch=old.owner_epoch,
            captured_request_sha256=capture['request_sha256'],prekill_positive_real_execute=True,
            capture_source_status=capture['source_status'],recovery_deadline_ns=t0_ns+10_000_000_000,
            route_deadline_ns=t0_ns+30_000_000_000)
        self.report['single_fault']=fault
        def recovered():
            if not any(r.get('event')=='recovered' and r.get('role')==victim for r in self.rows()): return False
            current=self.route(t0+10)
            if current.owner==old.owner or current.owner_epoch<=old.owner_epoch: return False
            value=self.alice.status()
            need(value['match']==self.match and value['snapshot']['incarnation']==self.incarnation,
                'recovery replaced match/room lifetime')
            if value['snapshot']['tick']<=before['tick']: return False
            snapshot,status=self.alice.control(value['snapshot'],42,2,0,1)
            need(status in (1,2),'recovery input rejected')
            duplicate,duplicate_status=self.alice.control(snapshot,42,2,0,1)
            need(duplicate_status==2 and duplicate['players']==snapshot['players'],'duplicate input reapplied')
            need(snapshot['players'][42]['seq']==2 and snapshot['players'][42]['x']==1 and
                snapshot['players'][42]['y']==1 and snapshot['players'][43]['seq']==1,'acknowledged state changed')
            for peer,player in [(self.alice,42),(self.bob,43)]:
                binding=peer.query()
                need(binding['session']==self.grants[player]['session'] and binding['room']==self.room,
                    'session/room binding changed')
                ticket=peer.match_status(self.tickets[player])
                need(scalar(ticket,9)==self.match and scalar(ticket,13)==self.room,'match ticket binding changed')
            return current
        current=self.wait('room_business_recovered',t0+10,recovered)
        fault['business_recovered_at_ns']=time.monotonic_ns()
        need(fault['business_recovered_at_ns']<=fault['recovery_deadline_ns'],'business recovery exceeded10seconds')
        after=self.sample('room_recovered')
        need(after[victim]!=pids[victim] and all(after[r]==pids[r] for r in ROLES if r!=victim),
            'replacement missing or bystander restarted'); fault['new_process']=birth(after[victim])
        def fenced():
            try:
                self.call('room.execute',old_request,'arena.room.ExecuteReply',port=self.ports[victim],
                    caller='lobby',token=self.room_token,target='room',deadline=t0+30)
            except RpcError as error:
                if error.status==7: return True
                raise
            raise GateFailure('restarted worker accepted exact old-owner request')
        self.wait('exact_old_route_revoked',t0+30,fenced); fault['old_route_rejected_at_ns']=time.monotonic_ns()
        need(fault['old_route_rejected_at_ns']<=fault['route_deadline_ns'],'old route rejection exceeded30seconds')
        fault.update(new_owner=current.owner,new_epoch=current.owner_epoch,
            recovery_ms=(fault['business_recovered_at_ns']-t0_ns)/1e6,
            route_revoke_ms=(fault['old_route_rejected_at_ns']-t0_ns)/1e6)
        need(self.inventory()==self.inventory_before,'assets changed before legitimate settlement')
        fault['recovery_inventory_unchanged']=True
        need(not self.report['proxy_errors'],'native frame proxy failed')

    def settlement(self):
        latest=self.wait('real_postgres_acknowledged_settlement',time.monotonic()+35,
            lambda:(value if (value:=self.alice.status())['phase']==5 else None))
        result=self.alice.result(self.match)
        need(result==self.bob.result(self.match)==latest['settlement'] and result['reason']==1,
            'terminal results disagree or match aborted')
        facts=self.query('SELECT state,final_tick,final_checksum FROM arena.game_match WHERE match_id=%s',(self.match,))
        receipts=self.query('SELECT settlement_id,state FROM arena.settlement WHERE match_id=%s',(self.match,))
        outbox=self.query('SELECT count(*) FROM arena.outbox WHERE settlement_id=%s',(self.match,))
        need(len(facts)==1 and facts[0][0]=='completed' and int(facts[0][1])==result['tick'] and
            int(facts[0][2])==result['checksum'],'public result lacks PostgreSQL facts')
        need(len(receipts)==1 and int(receipts[0][0])==self.match and receipts[0][1]=='committed' and
            outbox[0][0]==1,'settlement/outbox not unique and committed')
        participants=self.query('SELECT player_id,last_input_seq,final_x,final_y FROM arena.match_player '
            'WHERE match_id=%s ORDER BY player_id',(self.match,))
        need([(int(p),int(seq),int(x),int(y)) for p,seq,x,y in participants]==[(42,2,1,1),(43,1,-1,0)],
            'durable participant input ledger differs')
        inventory=self.inventory()
        for key in set(inventory)|set(self.inventory_before)|{'42:1','43:1'}:
            expected=10 if key in ('42:1','43:1') else 0
            need(inventory.get(key,0)-self.inventory_before.get(key,0)==expected,'canonical asset difference nonzero')
        need(self.alice.query()['room']==self.bob.query()['room']==0,'terminal membership not released')
        self.report['settlement']=dict(match=self.match,room=self.room,result_tick=result['tick'],
            checksum=str(result['checksum']),game_match=[dict(state=r[0],final_tick=int(r[1]),checksum=str(int(r[2]))) for r in facts],
            committed_receipts=[dict(settlement_id=int(r[0]),state=r[1]) for r in receipts],outbox_count=int(outbox[0][0]),
            participants=[dict(player=int(p),sequence=int(seq),x=int(x),y=int(y)) for p,seq,x,y in participants],
            inventory_before=self.inventory_before,inventory_after=inventory,
            legitimate_reward_per_player=10,asset_difference=0)

    def run(self):
        for phase,action in [('validate_artifacts',self.validate_artifacts),('private_pg_prepare',self.prepare_database),
            ('real_supervisor_start',self.start_supervisor),('managed_baseline',self.baseline),
            ('single_room_kill_recovery',self.single_fault),('real_settlement_asset_oracle',self.settlement)]:
            self.report['current_case']=phase
            action()
        admissions=[r for r in self.rows() if r.get('event')=='restart_budget_admitted']; recent=deque()
        for row in admissions:
            now=row['monotonic_seconds']
            while recent and now>=recent[0]+60: recent.popleft()
            recent.append(now); need(len(recent)<=5,'global restart window exceeded')
        need(len(admissions)==1 and admissions[0]['role']==self.report['single_fault']['victim'],
            'unexpected restart admission outside plan')
        self.report['restart_admissions']=admissions
        self.report['current_case']='native_stop_and_physical_cleanup'
        self.stop_supervisor()

    def close(self):
        # Always reach inherited owned-process/PG cleanup, including proxy errors.
        errors=[]
        try:
            if self.supervisor is not None and self.supervisor.poll() is None:
                self.supervisor.send_signal(signal.SIGTERM)
                try: self.supervisor.wait(timeout=50)
                except subprocess.TimeoutExpired:
                    self.report.update(passed=False,preliminary_cleanup_timeout=True)
        except Exception as error:
            errors.append(type(error).__name__)
        finally:
            for proxy in self.proxies.values():
                try: proxy.close()
                except Exception as error: errors.append(type(error).__name__)
            if errors: self.report.update(passed=False,proxy_cleanup_errors=errors)
            super().close()  # original bounded owned-group fallback + private PG close
            self.report['parent_thread_final']=len(os.listdir('/proc/self/task'))
            if self.report['parent_thread_final']!=self.report['parent_thread_baseline']:
                self.report.update(passed=False,parent_thread_leak=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute',action='store_true',required=True)
    parser.add_argument('--build-dir',type=Path,required=True)
    parser.add_argument('--build-evidence',type=Path,required=True)
    parser.add_argument('--descriptor-sha256',required=True)
    parser.add_argument('--pg-bin',type=Path,required=True); parser.add_argument('--pg-share',type=Path)
    parser.add_argument('--pg-lib',type=Path); parser.add_argument('--output-root',type=Path,required=True)
    parser.add_argument('--total-timeout',type=float,default=360); args=parser.parse_args()
    for name in ('build_dir','build_evidence','pg_bin','pg_share','pg_lib','output_root'):
        if getattr(args,name) is not None: setattr(args,name,getattr(args,name).resolve())
    need(240<=args.total_timeout<=480,'total timeout outside declared bounds'); os.umask(0o077)
    run_dir=args.output_root/(time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+str(os.getpid()))
    run_dir.mkdir(mode=0o700,parents=True); args.repository_root=ROOT
    args.descriptor=args.build_dir/'shared/generated/rpc.desc'
    for name,relative in dict(auth='services/auth/ArenaAuth',lobby='services/lobby/ArenaLobby',
        gateway='services/gateway/app/ArenaServer',room='services/room/worker/ArenaRoom').items():
        setattr(args,name,args.build_dir/relative)
    args.report=run_dir/'results.json'; test=None; report=dict(passed=False,full_day36_acceptance=False); before=None
    signal.signal(signal.SIGTERM,lambda *_:(_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        before=provenance(args); test=SingleRoom(args); test.report['provenance_before']=before; test.run()
    except (Exception,KeyboardInterrupt) as error:
        report.update(passed=False,error=type(error).__name__,failure_traceback=trace_locations(error))
        if isinstance(error,GateFailure): report['safe_diagnostic']=str(error)
        if test is not None: test.report.update(report)
    finally:
        signal.signal(signal.SIGTERM,signal.SIG_IGN); signal.signal(signal.SIGINT,signal.SIG_IGN)
        if test is not None:
            try: test.close()
            except Exception as error:
                test.report.update(passed=False,cleanup_error=type(error).__name__,cleanup_traceback=trace_locations(error))
            report=test.report
        try:
            after=provenance(args); report['provenance_after']=after
            need(before==after,'source/binary/descriptor provenance changed')
        except Exception as error: report.update(passed=False,provenance_error=type(error).__name__)
        output=json.dumps(report,indent=2)
        if test is not None: test.assert_no_secrets(output)
        with args.report.open('x') as stream: stream.write(output+'\n')
    print(json.dumps(dict(passed=report['passed'],report=str(args.report),error=report.get('error'),full_day36_acceptance=False)))
    return 0 if report['passed'] else 1

if __name__=='__main__': raise SystemExit(main())

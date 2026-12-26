from argparse import Namespace
from pathlib import Path
import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
import time

out=Path(__file__).resolve().parent
source=out.parents[1]
main=source.parents[2]
sys.path.insert(0,str(source/'tests/lobby'))
from LobbyProcessIntegrationTest import Acceptance

def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def read(p):
    return json.loads(Path(p).read_text())
def git(*args):
    return subprocess.check_output(['git',*args],cwd=source,text=True).strip()
def values(line):
    return {k:int(n) for k,n in (field.split('=',1) for field in line.split()[1:])}
pointer=read(out/'latest-release.json')
assert sha(pointer['evidence'])==pointer['sha256']
release=read(pointer['evidence'])
head=git('rev-parse','HEAD')
assert release['status']=='passed' and release['source_commit']==head
assert not git('status','--porcelain')
b=Path(release['view'])
assert all(sha(b/f)==h for f,h in release['ELFs'].items())
pg=main/'.cache/postgresql14/root/usr'
args=Namespace(repository_root=source,descriptor=b/'shared/generated/rpc.desc',
    auth=b/'services/auth/ArenaAuth',lobby=b/'services/lobby/ArenaLobby',
    gateway=b/'services/gateway/app/ArenaServer',room=b/'services/room/worker/ArenaRoom',
    pg_bin=pg/'lib/postgresql/14/bin',pg_share=pg/'share/postgresql/14',pg_lib=pg/'lib/x86_64-linux-gnu',
    report=out/'ordinary-production-room-idle32-verified.json')
class MuxAcceptance(Acceptance):
    def __init__(self, args):
        super().__init__(args, battle_ticks=120)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.mux_port = probe.getsockname()[1]
        assert self.mux_port not in self.ports.values()

    def command(self, role):
        command, environment = super().command(role)
        if role in ("gateway", "lobby"):
            environment.update(ARENA_LOBBY_INPUT_MUX_PORT=str(self.mux_port),
                               ARENA_LOBBY_INPUT_MUX_WINDOW="16",
                               ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW="8")
        if role == "lobby":
            environment.update(ARENA_ROOM_RPC_IDLE_CONNECTIONS="32",
                               ARENA_ROOM_RPC_IDLE_TIMEOUT_MS="100")
        if role in ("room-a", "room-b"):
            environment["ARENA_ROOM_RPC_CONNECTION_REUSE"] = "1"
        if role == "auth":
            environment["ARENA_AUTH_JWT_LIFETIME_SECONDS"] = "480"
        if role == "gateway":
            environment["ARENA_GATEWAY_ROOM_INPUT_LOG_AGGREGATE"] = "1"
        return command, environment

    def connected(self):
        process = self.children['gateway'].process
        if process is None or process.poll() is not None:
            return False
        base = Path('/proc')/str(process.pid)
        owned = set()
        for fd in (base/'fd').iterdir():
            try:
                target = os.readlink(fd)
            except FileNotFoundError:
                continue
            if target.startswith('socket:['):
                owned.add(target[8:-1])
        for line in (base/'net/tcp').read_text().splitlines()[1:]:
            fields = line.split()
            if (fields[3] == '01' and fields[9] in owned
                    and int(fields[2].split(':')[1],16) == self.mux_port):
                return True
        return False

start=time.monotonic()
stack=MuxAcceptance(args)
roles=('auth','storage','room-a','room-b','lobby','gateway')
try:
    stack.setup()
    stack.until(stack.connected, 'Gateway-owned established loopback mux socket', 5)
    journey=stack.unchanged_journey()
    lifetimes = []
    for grant in (stack.alice_grant, stack.bob_grant):
        payload = grant["token"].split(b".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + b"=" * (-len(payload) % 4)))
        assert type(claims["iat"]) is int and type(claims["exp"]) is int
        lifetimes.append(claims["exp"] - claims["iat"])
    assert lifetimes == [480, 480]

    public_replies=1
    for seq in range(2,7):
        state=stack.alice.status()
        result=stack.alice.control(state['snapshot'],42,seq,1,-1)
        assert result[1]==1
        public_replies+=1
    assert stack.alice.status()['snapshot']['players'][42]['seq']==6
    settlement=stack.actual_settlement()
    stack.sample('ordinary-match-settled')
    for role in ('gateway','lobby','room-b','room-a'):
        stack.children[role].stop()
    gateway_rows=stack.children['gateway'].log_paths[-1].read_text().splitlines()
    lobby_rows=stack.children['lobby'].log_paths[-1].read_text().splitlines()
    gateway=[values(line) for line in gateway_rows if line.startswith('gateway_room_input_admission ')]
    gateway_connection=[values(line) for line in gateway_rows if line.startswith('connection_admission ')]
    lobby=[json.loads(line) for line in lobby_rows if
           line.startswith('{"service":"lobby","event":"lobby_room_input_admission"')]
    mux_gateway=[values(line) for line in gateway_rows if line.startswith('gateway_room_input_mux ')]
    mux_lobby=[json.loads(line) for line in lobby_rows if line.startswith(
        '{"service":"lobby","event":"lobby_room_input_mux"')]
    assert len(gateway)==len(gateway_connection)==len(lobby)==len(mux_gateway)==len(mux_lobby)==1
    summary, = [json.loads(line) for line in gateway_rows if line.startswith(
        '{"schema_version":1,"service":"gateway","event":"gateway_room_input_log_summary"')]
    assert summary['drained'] and summary['pending']==0
    assert summary['started']==summary['ended']==summary['handler_events']==public_replies
    assert summary['replied']['0']==public_replies and sum(summary['replied'].values())==public_replies
    assert not any(summary['cancelled'].values())
    assert summary['retained_pairs']==public_replies and summary['suppressed_pairs']==0

    presence, = [values(line) for line in gateway_rows if line.startswith("gateway_lobby_presence ")]
    assert presence["heartbeats"] > 0 and presence["heartbeat_revoked"] == 0
    gm,lm=mux_gateway[0],mux_lobby[0]
    offer, = [values(line) for line in gateway_rows if line.startswith('gateway_room_input_offer_credit ')]
    assert offer['acquired'] == offer['decided'] == public_replies
    assert offer['drained'] == offer['active_full'] == offer['offer_full'] == offer['outbox_full'] == 0
    assert 0 < offer['max_residence_ns'] <= offer['residence_ns']
    assert 1 <= offer['peak_pending'] <= 8
    assert gm['enabled']==1 and gm['window']==16
    assert gm['requests']==gm['admitted']==gm['replies']==gm['completions']==public_replies
    assert gm['inflight']==gm['connector_pending']==0 and gm['stopped']==1
    assert lm['accepted']==lm['completed']==public_replies
    assert lm['admission_notices']==public_replies and lm['reserved_results']==0
    assert lm['active']==lm['cancelled']==0 and lm['stopped'] and lm['sessions']==1
    assert set(gateway[0])=={'pending_limit','rpc_admission_overloaded','rpc_completion_overloaded','rpc_physical_connection_overloaded'}
    assert not any(gateway[0].values())
    assert lobby[0]['inputs_on_publication']<=public_replies
    assert lobby[0]['inputs_on_publication']>0
    assert lobby[0]['service_overloaded']==lobby[0]['rpc_active_overloaded']==0
finally:
    stack.close()
assert not stack.report.get('service_cleanup_errors') and not stack.report.get('cleanup_errors')
assert stack.report['cluster_cleaned'] and stack.report['forced_kills']==0
assert stack.report['parent_fd_baseline']==stack.report['parent_fd_final']
assert {x['role'] for x in stack.report['shutdowns']}==set(roles)
for stopped in stack.report['shutdowns']:
    if stopped['role'] in ('auth','storage'):
        assert stopped['counters']['state']=='stopped'
    else:
        assert stopped['exit_code']==0 and not stopped['crash_injected']
rss={}
for sample in stack.report['physical_process_samples']:
    for role,row in sample['roles'].items():
        rss[role]=max(rss.get(role,0),row['rss_bytes'])
d={'scope':'Actual Gateway/Lobby split offers and final result RoomInput mux with two TCP/WebSocket bots and PostgreSQL settlement; no load SLO verdict',
   'source_commit':head,'release_evidence_sha256':pointer['sha256'],'elapsed_seconds':time.monotonic()-start,
   'actual_inputs_applied':public_replies,'inputs_replied_by_durable_publication':lobby[0]['inputs_on_publication'],
   'settled_in_postgresql':settlement['real_postgres_ack'],'final_tick':settlement['final_tick'],
   'room_membership_released':settlement['room_membership_released'],
   'all_owned_services_exit_zero':True,'postgres_cleaned':True,'forced_kills':0,
   'jwt_lifetime_seconds':lifetimes[0],'gateway_lobby_presence':presence,
   'room_input_log_summary':summary,'gateway_input_admission':gateway[0],'gateway_mux':gm,'lobby_mux':lm,'gateway_connections':gateway_connection[0],
   'sampled_peak_rss_bytes':rss,'gateway_offer_credits':offer}
p=out/'ordinary-production-room-idle32-result.json'
assert not p.exists()
p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+chr(10))
print(json.dumps({'path':str(p),'sha256':sha(p),**d},ensure_ascii=False))

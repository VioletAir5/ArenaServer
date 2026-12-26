"""Normal private login workload and typed cross-process log acceptance."""
from argparse import Namespace
from collections import Counter,defaultdict
from pathlib import Path
import hashlib,hmac,json,re,secrets,socket,sys,tempfile,threading,time
project=Path(__file__).resolve().parents[2]
build,out=map(Path,sys.argv[1:3])
count=int(sys.argv[3])
assert 1<=count<=1000
configured=len(sys.argv)>4 and sys.argv[4]=='keyed'
key=secrets.token_bytes(32) if configured else None
for folder in ('tests/lobby','tests/shared/logging'):
    sys.path.insert(0,str(project/folder))
from ServiceStackFixture import ServiceStack
from StructuredLogSchemaTest import validate_record
pg=Path('/home/wzt/ArenaServer/.cache/postgresql14/root/usr')
args=Namespace(repository_root=project,descriptor=build/'shared/generated/rpc.desc',
    auth=build/'services/auth/ArenaAuth',lobby=build/'services/lobby/ArenaLobby',
    gateway=build/'services/gateway/app/ArenaServer',room=build/'services/room/worker/ArenaRoom',
    pg_bin=pg/'lib/postgresql/14/bin',pg_share=pg/'share/postgresql/14',pg_lib=pg/'lib/x86_64-linux-gnu',
    report=out)
roles={'gateway','lobby','auth','storage'}
packets=[]
reader_errors=[]
stopped=threading.Event()
close_stats={}
tokens=set()
public=0
started=time.monotonic()
with tempfile.TemporaryDirectory(prefix='arena-chain-log-') as temp:
    destination=Path(temp)/'events.sock'
    class Stack(ServiceStack):
        def __init__(self,args):
            super().__init__(args)
            if key:
                self.secrets=(*self.secrets,key.hex())

        def command(self,role):
            command,env=super().command(role)
            if role in roles:
                env['ARENA_STRUCTURED_LOG_SOCKET']=str(destination)
            env.pop('ARENA_STRUCTURED_LOG_PLAYER_KEY',None)
            if key and role in {'auth','lobby'}:
                env['ARENA_STRUCTURED_LOG_PLAYER_KEY']=key.hex()
            return command,env
    with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as socket_reader:
        socket_reader.bind(str(destination))
        socket_reader.settimeout(.1)
        def receive():
            while True:
                try:
                    record,_,flags,_=socket_reader.recvmsg(4096)
                    if flags&socket.MSG_TRUNC or len(packets)>=100000:
                        if not reader_errors:reader_errors.append('collector bounds')
                    else:packets.append(record)
                except TimeoutError:
                    if stopped.is_set():return
        stack=Stack(args)
        thread=threading.Thread(target=receive)
        thread.start()
        try:
            stack.setup()
            for index in range(count):
                websocket=bool(index%2)
                peer=stack.connect(websocket)
                try:
                    name,player=(b'bob',43) if websocket else (b'alice',42)
                    grant=peer.login(name)
                    assert grant['player']==player
                    token=grant['token']
                    tokens.add(token.encode() if isinstance(token,str) else token)
                    public+=1
                finally:
                    peer.close()
                    stack.peers.remove(peer)
        finally:
            try:
                for role in ('gateway','lobby','auth','storage'):
                    child=stack.children[role]
                    if child.process is None:continue
                    child.stop()
                    text=child.log_paths[-1].read_text(encoding='utf-8',errors='strict')
                    if role=='gateway':
                        gateway_ok=len(re.findall(r'(?m)event=request_end .*?msg_id=10 code=0(?: |$)',text))
                    regex=r'structured_log_close service='+role+r' written=(\d+) pending=(\d+) dropped=(\d+) critical_pending=(\d+) sink_failures=(\d+)'
                    once=re.findall(regex,text)
                    if len(once)==1:
                        close_stats[role]=dict(zip(('written','pending','dropped','critical_pending','sink_failures'),map(int,once[0])))
            finally:
                try:stack.close()
                finally:
                    stopped.set();thread.join(3)
                    assert not thread.is_alive()
assert public==count and not reader_errors and packets
assert not stack.report.get('service_cleanup_errors')
assert {row['role'] for row in stack.report['shutdowns']}==roles|{'room-a','room-b'}
assert all(row.get('exit_code',0)==0 and not row.get('crash_injected',False) for row in stack.report['shutdowns'])
assert stack.report.get('forced_kills',0)==0
raw=b''.join(packets)
stack.assert_no_secrets(raw.decode('utf-8'))
assert not any(token in raw for token in tokens if token)
del raw,tokens
records=[validate_record(packet) for packet in packets]
sources=Counter(row['service'] for row in records)
grouped=defaultdict(Counter)
requests=defaultdict(lambda: defaultdict(Counter))
player_data=defaultdict(Counter)
for row in records:
    if row['event']=='rpc_result' and row['operation']=='rpc' and row['error_code']==0:
        trace=(row['trace_id'],row['request_id'])
        grouped[trace][row['service']]+=1
        requests[trace][row['rpc_request_id']][row['service']]+=1
        if row['player_hash'] is not None:
            player_data[trace][(row['service'],row['player_hash'])]+=1
# Four RPCs are confirmed by the application call sites: gateway→lobby,
# lobby→auth, auth→storage account lookup, lobby→storage player lookup.
# The gateway client and lobby server contribute one terminal event each.
# RPC request IDs are per client and can coincide across the four calls.
expected=Counter(gateway=1,lobby=3,auth=2,storage=2)
edges=(Counter(gateway=1,lobby=1),Counter(lobby=1,auth=1),
       Counter(auth=1,storage=1),Counter(lobby=1,storage=1))
def matches_rpc_edges(items,remaining):
    if not items:
        return all(not any(item.values()) for item in remaining)
    edge,*rest=items
    for index,footprint in enumerate(remaining):
        if all(footprint[role]>=value for role,value in edge.items()):
            copy=list(remaining)
            copy[index]=footprint-edge
            if matches_rpc_edges(rest,copy):
                return True
    return False
complete=[trace for trace,footprint in grouped.items()
          if footprint==expected and matches_rpc_edges(edges,list(requests[trace].values()))]
wide=[footprint for footprint in grouped.values() if footprint.keys()==roles]
assert sources.keys()==roles and close_stats.keys()==roles
for role,value in close_stats.items():
    assert value['written']==sources[role]
    assert not any(value[k] for k in ('pending','dropped','critical_pending','sink_failures'))
result={'scope':'Healthy normal Gateway→Lobby→Auth→Storage login traces for this run, four live services and two Room processes. This denominator covers the selected login scenario.',
    'public_successful_logins':public,'gateway_observed_successful_login_ends':gateway_ok,
    'validated_ndjson_records':len(records),'observed_records_by_service':dict(sources),
    'trace_footprints': [
        {'service_counts': dict(footprint), 'count': groups}
        for shape, groups in Counter(tuple(sorted(x.items())) for x in wide).items()
        for footprint in [dict(shape)]
    ],
    'exact_complete_successful_traces':len(complete),'four_role_groups':len(wide),
    'complete_trace_ratio':len(complete)/count,'secret_matches_in_collector':0,'close_counters':close_stats,
    'healthy_shutdowns':len(stack.report['shutdowns']),'forced_kills':0,'elapsed_s':time.monotonic()-started}
player_joined=0
player_counts=Counter()
unresolvable=sum(count for trace,rows in player_data.items() if trace not in complete for count in rows.values())
if key:
    # Independent HMAC implementation. Complete roots share the Gateway
    # nonce and monotonic request ID, so their order is the workload order.
    assert len({t[0].rsplit('-',1)[0] for t in complete})==1
    for index, trace in enumerate(sorted(complete,key=lambda t:t[1])):
        player=43 if index%2 else 42
        expected=hmac.digest(key,b'arena-player-log-v1:'+player.to_bytes(8,'big'),'sha256').hex()
        if player_data[trace]==Counter({('auth',expected):1,('lobby',expected):1}):
            player_joined+=1
            player_counts['websocket' if index%2 else 'tcp']+=1
if complete:
    result['example_trace_id']=complete[0][0]
result.update(keyed_player_logging=configured,
              paired_exact_player_hashes=player_joined,
              paired_by_transport=dict(player_counts),
              pseudonym_records=sum(sum(values.values()) for values in player_data.values()),
              pseudonym_outside_complete_trace=unresolvable,
              verified_scope='successful Auth and Lobby RPCs after verified identity and committed session')

result['artifact_sha256']={key:hashlib.sha256(getattr(args,key).read_bytes()).hexdigest() for key in ('descriptor','auth','lobby','gateway','room')}
out.write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,ensure_ascii=False),flush=True)
assert len(complete)==gateway_ok==public==len(wide), 'login trace denominator mismatch'
assert unresolvable==0
if configured:
    assert player_joined==count and result['pseudonym_records']==2*count, 'player hash mismatch'
else:
    assert result['pseudonym_records']==0, 'player hash should remain opt-in'

"""Healthy private Gateway and Lobby JSON delivery."""
from argparse import Namespace
from collections import Counter,defaultdict
from pathlib import Path
import hashlib,json,re,socket,sys,tempfile,threading,time
root=Path(__file__).resolve().parents[2]
build,out=map(Path,sys.argv[1:])
for folder in ('tests/lobby','tests/shared/logging'):
    sys.path.insert(0,str(root/folder))
from ServiceStackFixture import ServiceStack
from StructuredLogSchemaTest import validate_record
pg=Path('/home/wzt/ArenaServer/.cache/postgresql14/root/usr')
args=Namespace(repository_root=root,descriptor=build/'shared/generated/rpc.desc',
    auth=build/'services/auth/ArenaAuth',lobby=build/'services/lobby/ArenaLobby',
    gateway=build/'services/gateway/app/ArenaServer',room=build/'services/room/worker/ArenaRoom',
    pg_bin=pg/'lib/postgresql/14/bin',pg_share=pg/'share/postgresql/14',pg_lib=pg/'lib/x86_64-linux-gnu',
    report=out)
records=[]
failures=[]
stopping=threading.Event()
close_stats={}
tokens=[]
with tempfile.TemporaryDirectory(prefix='arena-log-') as temp:
    target=Path(temp)/'events.sock'
    class Stack(ServiceStack):
        def command(self,role):
            command,env=super().command(role)
            if role in ('gateway','lobby'):
                env['ARENA_STRUCTURED_LOG_SOCKET']=str(target)
            return command,env
    with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as collector:
        collector.bind(str(target))
        collector.settimeout(.1)
        def receive():
            while True:
                try:
                    value,_,flags,_=collector.recvmsg(4096)
                    if flags&socket.MSG_TRUNC or len(records)>=8192:
                        if not failures:failures.append('collector bounds')
                    else:records.append(value)
                except TimeoutError:
                    if stopping.is_set():return
        stack=Stack(args)
        reader=threading.Thread(target=receive)
        reader.start()
        try:
            stack.setup()
            begin=time.time_ns()//1_000_000
            for name,player in [('alice',42),('bob',43)]:
                grant=stack.connect(name=='bob').login(name.encode())
                assert grant['player']==player
                tokens.append(grant['token'])
            end=time.time_ns()//1_000_000
        finally:
            try:
                for peer in stack.peers:peer.close()
                for role in ('gateway','lobby'):
                    child=stack.children[role]
                    if child.process is not None:
                        child.stop()
                        text=child.log_paths[-1].read_text(encoding='utf-8')
                        pat=r'structured_log_close service='+role+r' written=(\d+) pending=(\d+) dropped=(\d+) critical_pending=(\d+) sink_failures=(\d+)'
                        rows=re.findall(pat,text)
                        if len(rows)==1:
                            close_stats[role]=dict(zip(('written','pending','dropped','critical_pending','sink_failures'),map(int,rows[0])))
            finally:
                try:stack.close()
                finally:
                    stopping.set();reader.join(3)
                    assert not reader.is_alive()
assert records and not failures
parsed=[validate_record(raw) for raw in records]
data=b''.join(records)
stack.assert_no_secrets(data.decode('utf-8'))
assert not any((t.encode() if isinstance(t,str) else t) in data for t in tokens if t)
roles=Counter(r['service'] for r in parsed)
assert set(roles)=={'gateway','lobby'}==set(close_stats)
for role,stats in close_stats.items():
    assert stats['written']==roles[role]
    assert not any(stats[k] for k in ('pending','dropped','critical_pending','sink_failures'))
shared=defaultdict(set);during=defaultdict(set)
for r in parsed:
    if r['event']=='rpc_result' and r['operation']=='rpc' and r['error_code']==0:
        key=r['trace_id'],r['request_id']
        shared[key].add(r['service'])
        if begin<=r['timestamp_unix_ms']<=end:
            during[key].add(r['service'])
count=sum(v=={'gateway','lobby'} for v in shared.values())
during_count=sum(v=={'gateway','lobby'} for v in during.values())
assert count>0 and during_count>=2
assert stack.report.get('forced_kills',0)==0
assert not stack.report.get('service_cleanup_errors')
assert {row['role'] for row in stack.report['shutdowns']}=={'gateway','lobby','auth','storage','room-a','room-b'}
assert all(row.get('exit_code',0)==0 and not row.get('crash_injected',False) for row in stack.report['shutdowns'])
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
e={'scope':'Healthy TCP and WebSocket login scenario and real Gateway/Lobby diagnostic ingestion. No exact business trace denominator or whole Day37 acceptance.',
 'valid_json_records':len(parsed),'records_by_service':dict(roles),'matched_success_trace_groups':count,
 'matched_success_trace_groups_during_login_window':during_count,'successful_public_logins':2,
 'secret_matches':0,'normal_exits_without_forced_kill':0==stack.report.get('forced_kills',0),
 'normal_exit_log_counters':close_stats,'gateway_sha256':sha(args.gateway),'lobby_sha256':sha(args.lobby)}
out.write_text(json.dumps(e,indent=2)+'\n')
print(json.dumps(e))

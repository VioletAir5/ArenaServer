from argparse import Namespace
from collections import Counter, defaultdict
from pathlib import Path
import hashlib,json,re,socket,sys,tempfile,threading,time,xml.etree.ElementTree as ET

source=Path(__file__).resolve().parents[2]
for folder in ('tests/lobby','tests/shared/logging'):
    sys.path.insert(0,str(source/folder))
from LobbyProcessIntegrationTest import Acceptance
from StructuredLogSchemaTest import validate_record

main=source.parents[2]
build_file=Path(sys.argv[1])
report=build_file.parent/'production-room-journey.json'
build=json.loads(build_file.read_text())
assert build['status']=='passed'
view=Path(build['view'])
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert all(sha(source/name)==h for name,h in build['source_pins'].items())
assert all(sha(view/name)==h for name,h in build['artifacts'].items())
xml=Path(build['room_context_xml']['path'])
assert sha(xml)==build['room_context_xml']['sha256']
xml_properties={p.attrib['name']:p.attrib['value'] for p in ET.parse(xml).iter('property')}
fixture_rows=[]
for role in ('lobby','room'):
    value=xml_properties['known_context_'+role+'_ndjson_hex']
    rows=[validate_record(raw) for raw in bytes.fromhex(value).splitlines(keepends=True)]
    assert len(rows)==3 and all(row['service']==role and row['error_code']==0 for row in rows)
    fixture_rows.extend(rows)
assert len({row['trace_id'] for row in fixture_rows})==1
assert Counter(row['rpc_request_id'] for row in fixture_rows)=={1:2,2:2,3:2}
pg=main/'.cache/postgresql14/root/usr'
args=Namespace(repository_root=source,descriptor=view/'shared/generated/rpc.desc',
    auth=view/'services/auth/ArenaAuth',lobby=view/'services/lobby/ArenaLobby',
    gateway=view/'services/gateway/app/ArenaServer',room=view/'services/room/worker/ArenaRoom',
    pg_bin=pg/'lib/postgresql/14/bin',pg_share=pg/'share/postgresql/14',pg_lib=pg/'lib/x86_64-linux-gnu',
    report=report)
records=[]
collector_errors=[]
stop=threading.Event()
start=time.monotonic()
with tempfile.TemporaryDirectory(prefix='arena-room-log-') as workspace:
    path=Path(workspace)/'events.sock'
    class NormalJourney(Acceptance):
        def command(self,role):
            command,env=super().command(role)
            env['ARENA_STRUCTURED_LOG_SOCKET']=str(path)
            return command,env
    with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as collector:
        collector.bind(str(path))
        collector.settimeout(.1)
        def receive():
            while True:
                try:
                    message,_,flags,_=collector.recvmsg(4096)
                    if flags&socket.MSG_TRUNC or len(records)>=10000:
                        if not collector_errors:
                            collector_errors.append('collector bounds')
                    else:
                        records.append(message)
                except TimeoutError:
                    if stop.is_set():
                        return
        stack=NormalJourney(args,battle_ticks=100)
        reader=threading.Thread(target=receive)
        reader.start()
        try:
            stack.setup()
            journey=stack.unchanged_journey()
            settlement=stack.actual_settlement()
        finally:
            try:
                stack.close()
            finally:
                stop.set()
                reader.join(3)
                assert not reader.is_alive()
assert not collector_errors and records
assert not stack.report.get('service_cleanup_errors') and not stack.report.get('cleanup_errors')
assert stack.report['cluster_cleaned'] and stack.report['parent_fd_baseline']==stack.report['parent_fd_final']
normal_roles={'gateway','lobby','auth','storage','room-a','room-b'}
assert {row['role'] for row in stack.report['shutdowns']}==normal_roles
assert all(row.get('exit_code',0)==0 and not row.get('crash_injected',False) for row in stack.report['shutdowns'])
assert stack.report['forced_kills']==0
payload=b''.join(records)
stack.assert_no_secrets(payload.decode('utf-8'))
for grant in (stack.alice_grant,stack.bob_grant):
    token=grant['token']
    if isinstance(token,str):
        token=token.encode()
    assert token and token not in payload
del payload
rows=[validate_record(raw) for raw in records]
sources=Counter(row['service'] for row in rows)
assert set(sources)=={'gateway','lobby','auth','storage','room'}
groups=defaultdict(Counter)
for row in rows:
    if row['event']=='rpc_result' and row['error_code']==0:
        key=(row['trace_id'],row['request_id'],row['rpc_request_id'])
        groups[key][row['service']]+=1
worker=[result for result in groups.values() if result['room']]
matched=[result for result in worker if result==Counter(lobby=1,room=1)]
close_stats={}
for role in sorted(normal_roles):
    name='room' if role.startswith('room-') else role
    logfile=Path(stack.report['logs'])/stack.children[role].log_paths[-1].name
    pattern=r'structured_log_close service='+name+r' written=([0-9]+) pending=([0-9]+) dropped=([0-9]+) critical_pending=([0-9]+) sink_failures=([0-9]+)'
    found=re.findall(pattern,logfile.read_text())
    assert len(found)==1
    close_stats[role]=dict(zip(('written','pending','dropped','critical_pending','sink_failures'),map(int,found[0])))
assert all(not any(v[k] for k in ('pending','dropped','critical_pending','sink_failures')) for v in close_stats.values())
assert close_stats['room-a']['written']+close_stats['room-b']['written']==sources['room']
for role in normal_roles-{'room-a','room-b'}:
    assert close_stats[role]['written']==sources[role]
result={'scope':'Private healthy six-process match. Lobby-owned background RPC roots are correlated to Room, independent of Gateway roots.',
        'tcp_and_websocket':journey['tcp_and_websocket'],'real_postgres_ack':settlement['real_postgres_ack'],
        'room_membership_released':settlement['room_membership_released'],'final_tick':settlement['final_tick'],
        'validated_ndjson_records':len(rows),'records_by_service':dict(sources),
        'room_successful_rpc_traces':len(worker),'room_traces_joined_to_lobby':len(matched),
        'room_trace_coverage':len(matched)/len(worker) if worker else 0,
        'known_context_rpc_records_validated':len(fixture_rows),'sensitive_field_matches':0,
        'forced_kills':0,'healthy_shutdowns':len(stack.report['shutdowns']),'postgres_cleaned':True,
        'close_counters':close_stats,'elapsed_s':time.monotonic()-start,
        'standard_build_evidence_sha256':sha(build_file),'fixtures':{'battle_ticks':100}}
report.write_text(json.dumps(result,indent=2)+chr(10))
print(json.dumps(result,ensure_ascii=False),flush=True)
assert len(worker)>100 and len(matched)==len(worker)

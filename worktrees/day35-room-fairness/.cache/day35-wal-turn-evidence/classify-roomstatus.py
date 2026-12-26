from pathlib import Path
from datetime import datetime
from google.protobuf import descriptor_pb2,descriptor_pool,message_factory
import ast,hashlib,json,re,struct,sys,zlib
c=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
run=Path(sys.argv[1])
e=json.loads((run/'evidence.json').read_text())
audit_path=run/'runtime-audit-dual-splice.json'
a=json.loads(audit_path.read_text())
assert a['all_known_owned_births_gone'] and a['fixture_closed']
root=Path(e['root'])
p=c/'tests/storage/PersistentGatewayTest.py'
node=next(x for x in ast.parse(p.read_text()).body if isinstance(x,ast.FunctionDef) and x.name=='read_journal_records')
def require(condition,description):
    if not condition:raise ValueError(description)
ns=dict(require=require,struct=struct,zlib=zlib)
exec(compile(ast.Module(body=[node],type_ignores=[]),str(p),'exec'),ns)
wal=root/'state/lobby/authority.wal'
records, revision=ns['read_journal_records'](wal.read_bytes())
assert revision==a['wal_headers_only_no_business_values']['last_revision']
pool=descriptor_pool.DescriptorPool()
for descriptor in descriptor_pb2.FileDescriptorSet.FromString(Path(__file__).with_name('lobby-domain.desc').read_bytes()).file:
    pool.Add(descriptor)
def read_schema(type_name,key):
    return message_factory.GetMessageClass(pool.FindMessageTypeByName(type_name)).FromString(records[key])
core=read_schema('arena.lobby_state.CoreCheckpoint','authority/core')
meta=read_schema('arena.lobby_meta.Metadata','authority/meta')
by_connection={t.connection_id:t.player_id for t in meta.transports}
by_player={r.snapshot.player_id:r.snapshot.room_id.value for r in core.registry.entries if r.snapshot.HasField('room_id')}
by_room={room.room_id:room.managed.match_id for room in core.registry.rooms if room.HasField('managed')}
gateway,=sorted((root/'logs').glob('gateway-*.log'))
pattern=re.compile(r'event=request_(start|end) connection_id=(\d+) request_id=(\d+) msg_id=(\d+) code=(\d+)')
starts={}
timeouts={}
ready_by_connection={}
def when(line):
    return datetime.fromisoformat(line[1:24])
for line in gateway.open():
    if m:=pattern.search(line):
        stage=m[1]; cid,rid,msg,code=map(int,m.groups()[1:]); t=when(line)
        if msg==54 and stage=='end' and code==0:
            ready_by_connection.setdefault(cid,[]).append(t)
        if msg!=56:
            continue
        req=(cid,rid)
        if stage=='start':
            assert req not in starts
            starts[req]=t
        if stage=='end' and code==1004:
            assert req in starts and req not in timeouts
            timeouts[req]=t
rooms=set()
outputs=[]
for (cid,rid),end in timeouts.items():
    pid=by_connection.get(cid)
    room=by_player.get(pid)
    rooms.add(room)
    start=starts[cid,rid]
    outputs.append({'connection':cid,'request':rid,'room_from_final_WAL':room,'match_from_final_WAL':by_room.get(room),
                    'start':start.isoformat(),'timeout_ms':round((end-start).total_seconds()*1000),
                    'ready_success_before_request':any(t<=start for t in ready_by_connection.get(cid,[]))})
lobby,=sorted((root/'logs').glob('lobby-*.log'))
phases={}
ticks={}
pattern=re.compile(r'event=room_phase match_id=(\d+) room_id=(\d+) phase=(\w+) tick=(\d+)')
tick_pattern=re.compile(r'event=room_tick room_id=(\d+) incarnation=\d+ tick=(\d+)')
for line in lobby.open():
    if (m:=pattern.search(line)) and (room:=int(m[2])) in rooms:
        phases.setdefault(room,[]).append((when(line),m[3],int(m[4]),int(m[1])))
    if (m:=tick_pattern.search(line)) and (room:=int(m[1])) in rooms:
        ticks.setdefault(room,[]).append((when(line),int(m[2])))
for row in outputs:
    start=datetime.fromisoformat(row['start'])
    room=row['room_from_final_WAL']
    offset=lambda t:round((t-start).total_seconds()*1000)
    row['phase_publications']=[{'phase':phase,'tick':tick,'ms_from_request':offset(t),'match':match}
        for t,phase,tick,match in phases.get(room,[])]
    row['tick_publications']=[{'tick':tick,'ms_from_request':offset(t)} for t,tick in ticks.get(room,[]) if abs(offset(t))<2000]
out={'scope':'Exact Gateway timing and phase/tick publication logs. Candidate room mapping is from final WAL transport and registry; no per-request Lobby wait or authorization decision is inferred.',
     'source_commit':e['source_commit'],'audit_sha256':hashlib.sha256(audit_path.read_bytes()).hexdigest(),
     'source_wal_revision':revision,'requests':outputs}
path=run/'roomstatus-timeouts-closed-wal.json'
path.write_text(json.dumps(out,indent=2)+'\n')
print(json.dumps(out))

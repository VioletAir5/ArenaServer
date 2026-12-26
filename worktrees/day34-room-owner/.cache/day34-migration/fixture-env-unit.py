from pathlib import Path
import json
import os
import sys
from types import SimpleNamespace
sys.path.insert(0,str(Path('tests/lobby').resolve()))
from ServiceStackFixture import ServiceStack
value=ServiceStack.__new__(ServiceStack)
value.args=SimpleNamespace(room=Path('/unused/ArenaRoom'),auth=Path('/unused/ArenaAuth'),
                           lobby=Path('/unused/ArenaLobby'),gateway=Path('/unused/ArenaServer'),
                           descriptor=Path('/unused/rpc.desc'))
value.room_roles=('room-a','room-b')
value.database='unused'
value.cluster=SimpleNamespace(root=Path('/unused/private'),environment=lambda _:dict(
    PGHOST='/unused/pg',PGPORT='5432',PGDATABASE='unused',PGUSER='unused',
    PGPASSWORD='database-only',ARENA_JWT_KEY='ambient-must-not-pass'))
value.ports={name:20000+index for index,name in enumerate(
    ('storage','storage-health','auth','auth-health','room-a','room-a-health','room-b','room-b-health',
     'lobby','lobby-health','gateway','gateway-health','gateway-ws'))}
value.configs={role:Path('/unused/private')/(role+'.json') for role in
               ('storage','auth','room-a','room-b','lobby','gateway')}
value.auth_token='a'*32
value.storage_token='s'*32
value.other_token='o'*32
value.lobby_token='l'*32
value.room_token='r'*32
value.signer_key='j'*32
value.battle_ticks=400;value.ready_ticks=600;value.grace_ms=10000
rooms={role:value.command(role)[1] for role in value.room_roles}
for role,environment in rooms.items():
    assert not any(key.startswith('PG') for key in environment)
    assert {key for key in environment if key.startswith('ARENA_')} == {
        'ARENA_NODE_ID','ARENA_HEALTH_PORT','ARENA_RUNTIME_CONFIG','ARENA_ROOM_PORT',
        'ARENA_ROOM_STATE_DIR','ARENA_ROOM_TOKEN'}
    assert environment['ARENA_NODE_ID']==role
    assert environment['ARENA_ROOM_STATE_DIR']==str(value.cluster.root/role)
    assert environment['ARENA_ROOM_TOKEN']==value.room_token
for role in ('auth','lobby','gateway'):
    environment=value.command(role)[1]
    assert not any(key.startswith('PG') for key in environment)
    if role!='auth':assert 'ARENA_JWT_KEY' not in environment
    if role!='lobby':assert 'ARENA_ROOM_TOKEN' not in environment
lobby=value.command('lobby')[1]
assert json.loads(lobby['ARENA_ROOM_NODES']) == [dict(nodeId=role,host='127.0.0.1',port=value.ports[role])
                                                for role in value.room_roles]
assert value.command('auth')[1]['ARENA_JWT_KEY']==value.signer_key
storage=value.command('storage')[1]
assert storage['PGPASSWORD']=='database-only'
assert json.loads(storage['ARENA_STORAGE_CALLER_TOKENS'])==dict(auth=value.storage_token,lobby=value.other_token)
assert 'ARENA_ROOM_TOKEN' not in storage
nodes=value.manifest()['nodes']
assert len(nodes)==6 and len({node['nodeId'] for node in nodes})==6
assert [(node['service'],node['nodeId']) for node in nodes if node['service']=='room']==[
    ('room','room-a'),('room','room-b')]
print(json.dumps({'fixture_environment_roles_checked':6,'physical_nodes':len(nodes),
                  'business_processes_started':0,'database_operations':0}))
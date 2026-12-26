from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import secrets
import socket
import subprocess
from contextlib import ExitStack

out = Path(__file__).resolve().parent
root = out.parents[1]
main = root.parents[2]
baseline = root.parent / 'day35-bounded-measurement/.cache/normal-check'
BASE = '65995ee778db1bbb51ae25a3df292e403c434d25'
CONTROLLER = 'tests/lobby/PublicFairnessController.py'
TEST = 'tests/lobby/PublicFairnessControllerTest.py'
FIXTURE = 'tests/lobby/PublicProcessFixture.py'
SETUP = 360

def read(p):
    return json.loads(Path(p).read_text())

def sha(p):
    h = hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda: f.read(1024*1024), b''):
            h.update(b)
    return h.hexdigest()

def git(*args):
    return subprocess.check_output(['git', *args], cwd=root, text=True).strip()

def alive(pid, born):
    try:
        stat = Path('/proc', str(pid), 'stat').read_text()
    except FileNotFoundError:
        return False
    return int(stat.rsplit(') ', 1)[1].split()[19]) == int(born)

def check_closed(c, expected):
    run = Path(c['run'])
    e = read(run/'evidence.json')
    assert sha(run/'evidence.json') == expected and e['controller_reaped']
    a = read(run/'runtime-audit-formation.json')
    assert a['fixture_closed'] and a['all_known_owned_births_gone']
    s = read(Path(c['root'])/'binding-3.json')
    assert s['closed'] and not s['cleanup_errors'] and not s['attestation_failed']
    assert all(not alive(x['pid'], x['birth']) for x in [*s['processes'],*s['roles'].values()])
    pe = e['public_result'].get('producer_evidence',{})
    if pe.get('takeover'):
        assert pe['reaped'] and pe['group_gone'] and not alive(pe['pid'],pe['birth'])
    return e

assert not git('status','--porcelain')
head = git('rev-parse','HEAD')
assert git('rev-parse','HEAD^') == BASE
check = read(out/'latest-debug.json')
assert sha(check['evidence'])==check['sha256']
v = read(check['evidence'])
assert v['status']=='passed' and v['parent']==BASE
assert all(sha(root/name)==d for name,d in v['source_pins'].items())
assert not any(x in git('diff','--name-only',BASE,head).splitlines()
               for x in (CONTROLLER, TEST))
first = read(out/'public-candidate.json')
check_closed(first,'148c134501849cc1666bc903e6f914d47758e40c8b3b45a6dd71f0b895193944')
control = root.parent/'day35-input-capacity/.cache/normal-check'
c = read(control/'public-candidate.json')
prior = check_closed(c,'975d093436600c0ababeab966261a22b3ad0f9cf1dba8fd1d961d4fe26242b4c')
assert sha(control/'sanitized-input-capacity-measurement.json')=='f4b4bc2b2aa47b3fb2581458e72958e59ace148b0d2faed630d461168509d051'
small=read(out/'ordinary-production-mux-result.json')
assert small['source_commit']==head and small['postgres_cleaned'] and small['all_owned_services_exit_zero']
assert small['gateway_mux']['replies']==small['lobby_mux']['completed']==6
old = read(c['spec'])
assert sha(c['spec'])==prior['spec_sha256']
spec = deepcopy(old)
f,p = spec['fixture'],spec['producer']
assert spec['measurement_setup_seconds']==SETUP and f['max_run_seconds']==SETUP+100 and spec['playing_workers']==16
assert f['capacity_environment']['ARENA_LOBBY_COORDINATOR_BATCH']=='256'
assert f['capacity_environment']['ARENA_LOBBY_COORDINATOR_DATA_BYTES']=='268435456'
prior_digest = 'a69cccb0daff6f62d6997c3f46e1b1b9cd2db5d6d33436800d7f69a882f72294'
assert sha(prior['release_evidence'])==prior['release_evidence_sha256']==prior_digest
previous = read(prior['release_evidence'])
assert all(sha(Path(f['build'])/name)==digest for name,digest in previous['ELFs'].items())
rel = read(out/'latest-release.json')
release_digest = rel['sha256']
assert sha(rel['evidence'])==release_digest
release = read(rel['evidence'])
assert release['status']=='passed' and release['source_commit']==head
build = Path(release['view'])
assert all(sha(build/name)==digest for name,digest in release['ELFs'].items())
assert set(release['ELFs'])==set(previous['ELFs'])
artifacts = {'auth':'services/auth/ArenaAuth',
             'descriptor':'shared/generated/rpc.desc',
             'gateway':'services/gateway/app/ArenaServer',
             'lobby':'services/lobby/ArenaLobby',
             'room':'services/room/worker/ArenaRoom'}
assert set(artifacts)==set(f['artifact_pins'])
assert all(f['artifact_pins'][role]==previous['ELFs'][name] for role,name in artifacts.items())
assert f['artifact_pins']['descriptor']==release['ELFs'][artifacts['descriptor']]
pins = {name:sha(root/name) for name in f['source_pins']}
assert CONTROLLER in pins
assert previous['source_commit']=='d349d60e3abc203b8dc75f26e02305bcf7c1f9de'
changed = set(git('diff','--name-only',previous['source_commit'],head).splitlines())
assert {name for name,h in pins.items() if h!=f['source_pins'][name]}==changed.intersection(pins)
for name in (
    'shared/include/rpc/MultiplexedChannel.h',
    'shared/src/rpc/MultiplexedChannel.cpp',
    'shared/src/rpc/MultiplexedClient.cpp',
    'shared/src/rpc/MultiplexedServer.cpp',
    'services/lobby/app/RoomInputMultiplexListener.cpp',
    'services/lobby/src/LobbyRpcHandlers.cpp',
    'services/gateway/src/net/LobbyClient.cpp',
    'tools/runtime/RunServices.py',
):
    pins[name]=sha(root/name)
for name,h in release['source_pins'].items():
    assert sha(root/name)==h,name
f['build']=str(build)
f['artifact_pins'].update({role:release['ELFs'][name] for role,name in artifacts.items()})
producer_name='tests/lobby/arena_public_hot_producer'
p.update(executable=str(build/producer_name),artifact_pin=release['ELFs'][producer_name])
assert 'input_mux_enabled' not in f and 'lobby-input-mux' not in f['ports']
mux_port=26114
assert mux_port not in f['ports'].values() and mux_port!=spec['operations_port']
f['input_mux_enabled']=True
f['ports']['lobby-input-mux']=mux_port
f['capacity_environment']['ARENA_LOBBY_INPUT_MUX_WINDOW']='64'
with ExitStack() as stack:
    for port in sorted(set(f['ports'].values())|{spec['operations_port']}):
        sock=stack.enter_context(socket.socket())
        sock.bind(('127.0.0.1',port))

suffix=secrets.token_hex(4)
fixture_root=main/'.cache'/('d35-public-'+suffix)
run=out/('public-production-mux-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+suffix)
assert not fixture_root.exists()
run.mkdir(mode=0o700)
nonce=secrets.token_hex(16)
spec['measurement_setup_seconds']=SETUP
f.update(root=str(fixture_root),repository=str(root),source_commit=head,source_pins=pins,max_run_seconds=SETUP+100)
pin=hashlib.sha256(json.dumps({'commit':head,'source_pins':pins,'service_artifacts':f['artifact_pins'],
    'capacity':f['capacity_environment'],'ports':f['ports'],'storage_workers':f['storage_workers'],'playing_workers':spec['playing_workers'],
    'setup_seconds':SETUP,'whole_seconds':f['max_run_seconds'],'operations_port':spec['operations_port']},
    sort_keys=True,separators=(',',':')).encode()).hexdigest()
p.update(root=str(fixture_root),repository=str(root),source_pins=pins,source_pin=pin,nonce=nonce)
f['observation_environment'].update(ARENA_NORMAL_ACK_REPORT_DIR=str(fixture_root/'reports'),ARENA_NORMAL_ACK_RUN_NONCE=nonce,ARENA_NORMAL_ACK_SOURCE_PIN=pin)
assert f['capacity_environment']=={**old['fixture']['capacity_environment'],'ARENA_LOBBY_INPUT_MUX_WINDOW':'64'}
assert f['ports']=={**old['fixture']['ports'],'lobby-input-mux':mux_port}
assert all(f[k]==old['fixture'][k] for k in f if k not in ('root','repository','source_commit','source_pins','build','artifact_pins','observation_environment','capacity_environment','ports','input_mux_enabled'))
assert all(f['observation_environment'][k]==old['fixture']['observation_environment'][k] for k in f['observation_environment'] if k not in ('ARENA_NORMAL_ACK_REPORT_DIR','ARENA_NORMAL_ACK_RUN_NONCE','ARENA_NORMAL_ACK_SOURCE_PIN'))
assert all(p[k]==old['producer'][k] for k in p if k not in
    ('root','repository','source_pins','source_pin','nonce','artifact_pin','executable'))
assert p['artifact_pin']==sha(p['executable'])
sp=run/'spec.json'
sp.write_text(json.dumps(spec,indent=2,sort_keys=True)+chr(10))
e={
    'status':'materialized_not_started','scope':'Production RoomInput multiplex window 64 carved from existing caps; unchanged Day35 load, due/ACK and measurement gates',
    'spec_sha256':sha(sp),'spec':str(sp),'root':str(fixture_root),'source_commit':head,'source_pin':pin,'nonce':nonce,
    'release_evidence':rel['evidence'],'release_evidence_sha256':release_digest,
    'prior_B256_evidence_sha256':sha(Path(c['run'])/'evidence.json'),
    'runner_sha256':sha(out/'run-public-cutoff-fairness.py'),'test_evidence_sha256':check['sha256']}
(run/'evidence.json').write_text(json.dumps(e,indent=2)+chr(10))
row={'run':str(run),'spec':str(sp),'root':str(fixture_root)}
(out/'public-candidate.json').write_text(json.dumps(row,indent=2)+chr(10))
print(json.dumps(row),flush=True)

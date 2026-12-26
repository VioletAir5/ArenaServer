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
parent = root.parent / 'day35-match-release'
baseline = parent / '.cache/normal-check-b256'
latest = root.parent / 'day35-cutoff-cost-no-copy/.cache/normal-check'
BASE = '47465bd4fb59682affb5e3812da403e3d5316e29'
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
assert set(git('diff','--name-only',BASE,head).splitlines()) == {CONTROLLER,TEST,FIXTURE}
v = read(out/'controller-tests.json')
assert v['status']=='passed' and v['source_commit']==head
assert all(sha(root/name)==d for name,d in v['source_pins'].items())

c = read(baseline/'public-candidate.json')
prior = check_closed(c,'f6884c17849f3d5ba5355962a4ee8de82814a7b8dfea8bf712497ae7494b8277')
check_closed(read(latest/'public-candidate.json'),'51fdc4cdb8d987a57460b4de799a110a2299ab3487d5e29e7c78958aeb1b740b')
old = read(c['spec'])
assert sha(c['spec'])==prior['spec_sha256']
spec = deepcopy(old)
f,p = spec['fixture'],spec['producer']
assert 'measurement_setup_seconds' not in spec and f['max_run_seconds']==300 and spec['playing_workers']==16
assert f['capacity_environment']['ARENA_LOBBY_COORDINATOR_BATCH']=='256'
assert f['capacity_environment']['ARENA_LOBBY_COORDINATOR_DATA_BYTES']=='268435456'
release_digest = 'e8301ab4fa6f11cf9d9be282a27314e4ab5bae7d25b40e90a9dc3006a13435c1'
assert sha(prior['release_evidence'])==prior['release_evidence_sha256']==release_digest
release = read(prior['release_evidence'])
assert release['status']=='passed' and release['source_commit']==BASE
assert all(sha(Path(f['build'])/name)==digest for name,digest in release['ELFs'].items())
pins = {rel:sha(root/rel) for rel in f['source_pins']}
assert CONTROLLER in pins
assert {rel for rel,d in pins.items() if d!=f['source_pins'][rel]} <= {CONTROLLER,TEST,FIXTURE}
for rel,d in release['source_pins'].items():
    assert sha(root/rel)==d,rel
with ExitStack() as stack:
    for port in sorted(set(f['ports'].values())|{spec['operations_port']}):
        sock=stack.enter_context(socket.socket())
        sock.bind(('127.0.0.1',port))

suffix=secrets.token_hex(4)
fixture_root=main/'.cache'/('d35-public-'+suffix)
run=out/('public-bounded-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+suffix)
assert not fixture_root.exists()
run.mkdir(mode=0o700)
nonce=secrets.token_hex(16)
spec['measurement_setup_seconds']=SETUP
f.update(root=str(fixture_root),repository=str(root),source_commit=head,source_pins=pins,max_run_seconds=SETUP+100)
pin=hashlib.sha256(json.dumps({'commit':head,'source_pins':pins,'service_artifacts':f['artifact_pins'],
    'capacity':f['capacity_environment'],'storage_workers':f['storage_workers'],'playing_workers':spec['playing_workers'],
    'setup_seconds':SETUP,'whole_seconds':f['max_run_seconds'],'operations_port':spec['operations_port']},
    sort_keys=True,separators=(',',':')).encode()).hexdigest()
p.update(root=str(fixture_root),repository=str(root),source_pins=pins,source_pin=pin,nonce=nonce)
f['observation_environment'].update(ARENA_NORMAL_ACK_REPORT_DIR=str(fixture_root/'reports'),ARENA_NORMAL_ACK_RUN_NONCE=nonce,ARENA_NORMAL_ACK_SOURCE_PIN=pin)
assert f['capacity_environment']==old['fixture']['capacity_environment'] and f['artifact_pins']==old['fixture']['artifact_pins']
assert all(f[k]==old['fixture'][k] for k in f if k not in ('root','repository','source_commit','source_pins','max_run_seconds','observation_environment'))
assert all(f['observation_environment'][k]==old['fixture']['observation_environment'][k] for k in f['observation_environment'] if k not in ('ARENA_NORMAL_ACK_REPORT_DIR','ARENA_NORMAL_ACK_RUN_NONCE','ARENA_NORMAL_ACK_SOURCE_PIN'))
assert p['artifact_pin']==old['producer']['artifact_pin'] and p['executable']==old['producer']['executable']
assert p['artifact_pin']==sha(p['executable'])
sp=run/'spec.json'
sp.write_text(json.dumps(spec,indent=2,sort_keys=True)+chr(10))
e={
    'status':'materialized_not_started','scope':'Bounded public setup, unchanged Day35 load, observation and durability gates',
    'spec_sha256':sha(sp),'spec':str(sp),'root':str(fixture_root),'source_commit':head,'source_pin':pin,'nonce':nonce,
    'release_evidence':prior['release_evidence'],'release_evidence_sha256':release_digest,
    'prior_B256_evidence_sha256':sha(Path(c['run'])/'evidence.json'),
    'runner_sha256':sha(out/'run-public-cutoff-fairness.py'),'test_evidence_sha256':sha(out/'controller-tests.json')}
(run/'evidence.json').write_text(json.dumps(e,indent=2)+chr(10))
row={'run':str(run),'spec':str(sp),'root':str(fixture_root)}
(out/'public-candidate.json').write_text(json.dumps(row,indent=2)+chr(10))
print(json.dumps(row),flush=True)

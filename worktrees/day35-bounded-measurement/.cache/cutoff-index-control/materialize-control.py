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
BASE = '93cd3bffee32f579a49082ea341495a8f037e84c'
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
assert head == BASE
check = read(baseline/'controller-tests.json')
assert check['source_commit']==head and check['status']=='passed'
assert sha(baseline/'controller-tests.json')=='f8230f470dfe4cc41388ac51fc939aa7bb8ece1862a0efc19cff6f22ef027568'
assert all(sha(root/name)==d for name,d in check['source_pins'].items())
index = root.parent/'day35-cutoff-index/.cache/normal-check'
check_closed(read(index/'public-candidate.json'),'9c609c4daf72eab69acf27b4c2380c82040ed96d67ec8f2909ad74bba3eb184c')
c = read(baseline/'public-candidate.json')
prior = check_closed(c,'452974562afdbed98a73485e9a0024a153d7b3119fa27b7eae8be20f9fefc292')
old = read(c['spec'])
assert sha(c['spec'])==prior['spec_sha256']
spec=deepcopy(old)
f,p=spec['fixture'],spec['producer']
assert spec['measurement_setup_seconds']==SETUP and f['max_run_seconds']==SETUP+100 and spec['playing_workers']==16
release = read(prior['release_evidence'])
assert prior['release_evidence_sha256']==sha(prior['release_evidence'])=='e8301ab4fa6f11cf9d9be282a27314e4ab5bae7d25b40e90a9dc3006a13435c1'
assert release['status']=='passed' and release['source_commit']=='47465bd4fb59682affb5e3812da403e3d5316e29'
assert all(sha(Path(f['build'])/name)==digest for name,digest in release['ELFs'].items())
assert all(sha(root/name)==digest for name,digest in f['source_pins'].items())
assert p['artifact_pin']==sha(p['executable'])
with ExitStack() as stack:
    for port in sorted(set(f['ports'].values())|{spec['operations_port']}):
        sock=stack.enter_context(socket.socket())
        sock.bind(('127.0.0.1',port))
suffix=secrets.token_hex(4)
fixture_root=main/'.cache'/('d35-public-'+suffix)
run=out/('public-bounded-control-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+suffix)
assert not fixture_root.exists()
run.mkdir(mode=0o700)
nonce=secrets.token_hex(16)
f['root']=str(fixture_root)
pin=hashlib.sha256(json.dumps({'commit':head,'source_pins':f['source_pins'],'service_artifacts':f['artifact_pins'],
    'capacity':f['capacity_environment'],'storage_workers':f['storage_workers'],'playing_workers':spec['playing_workers'],
    'setup_seconds':SETUP,'whole_seconds':f['max_run_seconds'],'operations_port':spec['operations_port']},
    sort_keys=True,separators=(',',':')).encode()).hexdigest()
assert pin==prior['source_pin']
p.update(root=str(fixture_root),nonce=nonce)
f['observation_environment'].update(ARENA_NORMAL_ACK_REPORT_DIR=str(fixture_root/'reports'),ARENA_NORMAL_ACK_RUN_NONCE=nonce)
assert all(f[k]==old['fixture'][k] for k in f if k not in ('root','observation_environment'))
assert all(f['observation_environment'][k]==old['fixture']['observation_environment'][k] for k in f['observation_environment'] if k not in ('ARENA_NORMAL_ACK_REPORT_DIR','ARENA_NORMAL_ACK_RUN_NONCE'))
assert all(p[k]==old['producer'][k] for k in p if k not in ('root','nonce'))
sp=run/'spec.json'
sp.write_text(json.dumps(spec,indent=2,sort_keys=True)+chr(10))
e={
    'status':'materialized_not_started','scope':'Pre-index control, unchanged Day35 load, durability and observation gates',
    'spec_sha256':sha(sp),'spec':str(sp),'root':str(fixture_root),'source_commit':head,'source_pin':pin,'nonce':nonce,
    'release_evidence':prior['release_evidence'],'release_evidence_sha256':prior['release_evidence_sha256'],
    'prior_B256_evidence_sha256':sha(Path(c['run'])/'evidence.json'),
    'runner_sha256':sha(out/'run-public-cutoff-fairness.py'),'test_evidence_sha256':sha(baseline/'controller-tests.json')}
(run/'evidence.json').write_text(json.dumps(e,indent=2)+chr(10))
row={'run':str(run),'spec':str(sp),'root':str(fixture_root)}
(out/'public-candidate.json').write_text(json.dumps(row,indent=2)+chr(10))
print(json.dumps(row),flush=True)

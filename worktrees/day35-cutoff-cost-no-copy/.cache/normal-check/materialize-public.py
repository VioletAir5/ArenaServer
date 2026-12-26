
from pathlib import Path
import copy, datetime, hashlib, json, os, secrets, socket, subprocess

os.umask(0o077)
scratch=Path(__file__).resolve().parent
source=scratch.parents[1]
main=source.parents[2]
existing=source.parent/'day35-room-fairness/.cache/day35-first-real-public-profile'
base='aaa43a105c50f80ee37a1998849819d0ce739229'
def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            digest.update(block)
    return digest.hexdigest()
def get(path): return json.loads(Path(path).read_text())
def git(*args):
    return subprocess.check_output(['git',*args],cwd=source,text=True).strip()
head=git('rev-parse','HEAD')
assert git('rev-parse','HEAD^')=='47465bd4fb59682affb5e3812da403e3d5316e29' and not git('status','--porcelain')
p=get(scratch/'latest-release.json')
assert sha(p['evidence'])==p['sha256']
release=get(p['evidence'])
assert release['status']=='passed' and release['base']==base
assert set(release['source_pins'])==set(git('diff','--name-only',base,head).splitlines())
assert all(sha(source/rel)==h for rel,h in release['source_pins'].items())
view=Path(release['view'])
assert all(sha(view/name)==digest for name,digest in release['ELFs'].items())

previous=get(existing/'active-materialization.json')
previous_run=Path(previous['run'])
assert previous_run.name=='actual-20261120-014102-b458f405'
assert sha(previous_run/'evidence.json')=='4f4fb52e9d5b925d819b82d88c696ed5d3a072c576f14cd775d443962e1b355e'
assert sha(previous_run/'runtime-audit-dual-splice.json')=='c2862359d2d33d799417c0121c09174a73905ffccaaa49f5de33301c3709dd02'
assert sha(previous['spec'])==get(previous_run/'evidence.json')['spec_sha256']
def stopped(root):
    closed=get(root/'binding-3.json')
    assert closed['closed'] and not closed['cleanup_errors'] and not closed['attestation_failed']
    for row in list(closed['processes'])+list(closed['roles'].values()):
        try:
            birth=Path('/proc',str(row['pid']),'stat').read_text().split(') ',1)[1].split()[19]
        except FileNotFoundError:
            continue
        assert int(birth)!=int(row['birth'])
stopped(Path(previous['root']))
prior_diagnostic=source.parent/'day35-same-room-tick-batch/.cache/coordinator-first-cutoff-current'
private=get(prior_diagnostic/'active-diagnostic.json')
stopped(Path(private['root']))
stopped(Path(get(source.parent/'day35-ready-publication-wake/.cache/normal-check/public-candidate.json')['root']))

stopped(Path(get('/home/wzt/ArenaServer/.cache/worktrees/day35-ready-reclaim-batch/.cache/normal-check/public-candidate.json')['root']))
stopped(Path(get('/home/wzt/ArenaServer/.cache/worktrees/day35-data-loan-phases/.cache/normal-check/public-candidate.json')['root']))
stopped(Path(get('/home/wzt/ArenaServer/.cache/worktrees/day35-data-loan-phases/.cache/normal-check-loan-repeat/public-candidate.json')['root']))
stopped(Path(get('/home/wzt/ArenaServer/.cache/worktrees/day35-ready-reclaim-batch/.cache/normal-check-loan-control/public-candidate.json')['root']))
stopped(Path(get('/home/wzt/ArenaServer/.cache/worktrees/day35-formation-timing/.cache/normal-check/public-candidate.json')['root']))
stopped(Path(get('/home/wzt/ArenaServer/.cache/worktrees/day35-ready-worker-dispatch/.cache/normal-check/public-candidate.json')['root']))
stopped(Path(get('/home/wzt/ArenaServer/.cache/worktrees/day35-create-submission/.cache/normal-check/public-candidate.json')['root']))
stopped(Path(get('/home/wzt/ArenaServer/.cache/worktrees/day35-create-submission/.cache/normal-check-create-repeat/public-candidate.json')['root']))
stopped(Path(get('/home/wzt/ArenaServer/.cache/worktrees/day35-match-control-batch/.cache/normal-check/public-candidate.json')['root']))
stopped(Path(get('/home/wzt/ArenaServer/.cache/worktrees/day35-first-roster/.cache/normal-check/public-candidate.json')['root']))
baseline=get(source.parent/'day35-match-release/.cache/normal-check/public-candidate.json')
closed=Path(baseline['run'])
assert sha(closed/'evidence.json')=='79b265fd560db70380e05aa82d23ea4a88bbbda4c1261b60581ce210d601d297'
assert sha(closed/'runtime-audit-formation.json')=='078a804987b19a1f6843aff7180122a74af0effb17c5729bb57038b98890990a'
assert sha(closed/'sanitized-ready-cutoff-chain.json')=='75e9769edf046d91807e552bb7685884274cb600387c177d6cf730ce4e2fef54'
stopped(Path(baseline['root']))
b256=get(source.parent/'day35-match-release/.cache/normal-check-b256/public-candidate.json')
b256_run=Path(b256['run'])
assert sha(b256_run/'evidence.json')=='f6884c17849f3d5ba5355962a4ee8de82814a7b8dfea8bf712497ae7494b8277'
assert sha(b256_run/'runtime-audit-formation.json')=='7909d692337b275f97adf7665f2d0fe2064bc64ea11076d1c948bbb0e3333e09'
stopped(Path(b256['root']))
b256_spec=get(b256['spec'])

baseline_spec=get(baseline['spec'])
spec=get(previous['spec'])
old=copy.deepcopy(spec)
f,producer=spec['fixture'],spec['producer']
assert spec['playing_workers']==16 and f['max_run_seconds']==300 and f['storage_workers']==5
ports=[]
try:
    for port in sorted(set(f['ports'].values())|{spec['operations_port']}):
        s=socket.socket()
        ports.append(s)
        s.bind(('127.0.0.1',port))
finally:
    for s in ports: s.close()
suffix=secrets.token_hex(4)
run=scratch/('public-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+suffix)
root=main/'.cache'/('d35-public-'+suffix)
assert not root.exists()
run.mkdir(mode=0o700)
nonce=secrets.token_hex(16)
tracked_pins=set(f['source_pins']) | {'shared/include/persistence/DurationStats.h'}
assert len(tracked_pins)<=256
pins={rel:sha(source/rel) for rel in sorted(tracked_pins)}
assert 'services/lobby/src/RoomCoordinator.cpp' in pins
assert all(old['fixture']['source_pins'][rel]==digest for rel,digest in pins.items()
           if rel not in release['source_pins'])
f['artifact_pins']={role:release['ELFs'][path] for role,path in {
    'lobby':'services/lobby/ArenaLobby','gateway':'services/gateway/app/ArenaServer',
    'room':'services/room/worker/ArenaRoom','auth':'services/auth/ArenaAuth',
    'descriptor':'shared/generated/rpc.desc'}.items()}
assert {r for r,h in f['artifact_pins'].items() if h!=old['fixture']['artifact_pins'][r]}=={'lobby'}
f.update(root=str(root),repository=str(source),build=str(view),source_commit=head,source_pins=pins)
capacity=f['capacity_environment']
assert capacity==baseline_spec['fixture']['capacity_environment']
assert capacity['ARENA_LOBBY_ROOM_COMMANDS']=='512'
assert capacity['ARENA_LOBBY_COORDINATOR_DATA_BYTES']=='268435456'
worker_profiles=json.loads(capacity['ARENA_ROOM_WORKER_PROFILES'])
inflight=sum(w['maxInflight'] for w in worker_profiles)
data_count=2*inflight
batch=min(data_count,int(capacity['ARENA_LOBBY_ROOM_COMMANDS'])//2)
assert inflight==128 and data_count==256 and batch==256
assert 'ARENA_LOBBY_COORDINATOR_BATCH' not in capacity
capacity['ARENA_LOBBY_COORDINATOR_BATCH']=str(batch)
source_pin=hashlib.sha256(json.dumps({'commit':head,'source_pins':pins,'artifacts':f['artifact_pins'],
    'capacity':f['capacity_environment'],'fixture_typed_capacity':{'storage_workers':f['storage_workers']},
    'controller_stage_capacity':{'Playing_workers':spec['playing_workers'],'MatchJoin':2,'login':4}},
    sort_keys=True,separators=(',',':')).encode()).hexdigest()
prod='tests/lobby/arena_public_hot_producer'
assert release['ELFs'][prod]==producer['artifact_pin']
producer.update(root=str(root),repository=str(source),executable=str(view/prod),nonce=nonce,
                source_pins=pins,source_pin=source_pin)
f['observation_environment'].update(ARENA_NORMAL_ACK_REPORT_DIR=str(root/'reports'),
    ARENA_NORMAL_ACK_RUN_NONCE=nonce, ARENA_NORMAL_ACK_SOURCE_PIN=source_pin)
assert all(spec[k]==old[k] for k in spec.keys()-{'fixture','producer'})
allowed={'root','repository','build','source_commit','source_pins','artifact_pins','observation_environment','capacity_environment'}
assert all(f[k]==old['fixture'][k] for k in f.keys()-allowed)
allowed={'ARENA_NORMAL_ACK_REPORT_DIR','ARENA_NORMAL_ACK_RUN_NONCE','ARENA_NORMAL_ACK_SOURCE_PIN'}
assert all(f['observation_environment'][k]==old['fixture']['observation_environment'][k]
           for k in f['observation_environment'].keys()-allowed)
assert set(producer)==set(old['producer'])
assert set(spec)==set(baseline_spec)
assert all(spec[k]==baseline_spec[k] for k in spec if k not in ('fixture','producer'))
assert all(f[k]==baseline_spec['fixture'][k] for k in f if k not in ('root','repository','build','source_commit','source_pins','artifact_pins','observation_environment','capacity_environment'))
assert all(f['observation_environment'][k]==baseline_spec['fixture']['observation_environment'][k] for k in f['observation_environment'] if k not in allowed)
assert all(producer[k]==baseline_spec['producer'][k] for k in producer if k not in ('root','repository','executable','source_pins','nonce','source_pin'))
assert capacity==b256_spec['fixture']['capacity_environment']==dict(baseline_spec['fixture']['capacity_environment'],ARENA_LOBBY_COORDINATOR_BATCH='256')
specfile=run/'spec.json'
specfile.write_text(json.dumps(spec,indent=2,sort_keys=True)+'\n')
run_evidence={'status':'materialized_not_started','scope':'Ordinary unchanged Day35 public workload no-copy cutoff cost and existing B256 candidate profile',
    'spec_sha256':sha(specfile),'spec':str(specfile),'root':str(root),'source_commit':head,'source_pin':source_pin,
    'nonce':nonce,'release_evidence':p['evidence'],'release_evidence_sha256':p['sha256'],
    'prior_formal_run_evidence_sha256':sha(previous_run/'evidence.json'),
    'runner_sha256':sha(scratch/'run-public-cutoff-fairness.py')}
(run/'evidence.json').write_text(json.dumps(run_evidence,indent=2)+'\n')
row={'run':str(run),'spec':str(specfile),'root':str(root)}
(scratch/'public-candidate.json').write_text(json.dumps(row,indent=2)+'\n')
print(json.dumps(row),flush=True)

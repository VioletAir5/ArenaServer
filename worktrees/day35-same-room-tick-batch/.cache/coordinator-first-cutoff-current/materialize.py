from pathlib import Path
import copy,datetime,hashlib,json,os,secrets,socket
n=Path(__file__).resolve().parent
r=n.parents[1]
m=r.parent/'day35-capacity-plan'
c=r.parent/'day35-room-fairness'
main=c.parents[2]
d=c/'.cache/day35-first-real-public-profile'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def assert_birth_gone(row):
    try:
        birth=int(Path('/proc',str(row['pid']),'stat').read_text().rsplit(') ',1)[1].split()[19])
    except FileNotFoundError:
        return
    assert birth!=row['birth']
prior=json.loads((d/'active-materialization.json').read_text())
prior_run=Path(prior['run'])
assert prior_run.name=='actual-20261120-014102-b458f405'
p=prior_run/'evidence.json'
a=prior_run/'runtime-audit-dual-splice.json'
assert sha(p)=='4f4fb52e9d5b925d819b82d88c696ed5d3a072c576f14cd775d443962e1b355e'
assert sha(a)=='c2862359d2d33d799417c0121c09174a73905ffccaaa49f5de33301c3709dd02'
data=json.loads(a.read_text())
assert data['fixture_closed'] and data['all_known_owned_births_gone']
closed=json.loads((Path(prior['root'])/'binding-3.json').read_text())
assert closed['closed'] and not closed['cleanup_errors'] and not closed['attestation_failed']
for row in [*closed['processes'],*closed['roles'].values()]:
    assert_birth_gone(row)
prior_spec=Path(prior['spec'])
assert sha(prior_spec)==json.loads(p.read_text())['spec_sha256']
spec=json.loads(prior_spec.read_text())
old=copy.deepcopy(spec)
f=spec['fixture']
producer=spec['producer']
ref=json.loads((r/'.cache/normal-check/latest-release.json').read_text())
formal=Path(ref['evidence'])
assert sha(formal)==ref['sha256']
release=json.loads(formal.read_text())
path=Path(json.loads((n/'active.json').read_text())['evidence'])
diag=json.loads(path.read_text())
assert diag['state']=='private_observer_ELF_built' and diag['clean_normal_release_sha256']==sha(formal)
assert not diag['formalDay35']
assert f['source_commit']==diag['source_commit']==release['mirror_head'] and f['repository']==str(m)
assert str(f['build'])==release['build_directory']
for section in ('dependencies','link_inputs','objects'):
    assert all(sha(Path(name))==value for name,value in diag[section].items())
view=Path(diag['view'])
expected=set(release['ELFs'])|{'shared/generated/rpc.desc'}
assert set(diag['ELFs'])==expected
assert all(sha(view/name)==digest for name,digest in diag['ELFs'].items())
lobby='services/lobby/ArenaLobby'
assert all(diag['ELFs'][name]==release['ELFs'][name] for name in expected-{'shared/generated/rpc.desc',lobby})
assert diag['ELFs'][lobby]!=release['ELFs'][lobby]
assert diag['ELFs']['shared/generated/rpc.desc']==f['artifact_pins']['descriptor']
assert all(sha(m/name)==digest==sha(r/name) for name,digest in f['source_pins'].items())
assert old['playing_workers']==16 and f['storage_workers']==5 and f['max_run_seconds']==300
held=[]
try:
    for port in sorted(set(f['ports'].values())|{spec['operations_port']}):
        s=socket.socket()
        s.bind(('127.0.0.1', port))
        held.append(s)
finally:
    for s in held:
        s.close()
suffix=secrets.token_hex(4)
date=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')
run=n/('normal-diagnostic-'+date+'-'+suffix)
run.mkdir(mode=0o700)
root=main/'.cache'/('d35-public-'+suffix)
assert not root.exists()
f['root']=str(root)
f['artifact_pins']['lobby']=diag['ELFs'][lobby]
f['build']=str(view)
producer['root']=str(root)
producer['executable']=str(view/'tests/lobby/arena_public_hot_producer')
assert producer['artifact_pin']==diag['ELFs']['tests/lobby/arena_public_hot_producer']
nonce=secrets.token_hex(16)
producer['nonce']=nonce
source_pin=hashlib.sha256(json.dumps({'commit':f['source_commit'],'source_pins':f['source_pins'],
    'artifacts':f['artifact_pins'],'capacity':f['capacity_environment'],
    'fixture_typed_capacity':{'storage_workers':f['storage_workers']},
    'controller_stage_capacity':{'Playing_workers':spec['playing_workers'],'MatchJoin':2,'login':4}},
    sort_keys=True,separators=(',',':')).encode()).hexdigest()
producer['source_pin']=source_pin
f['observation_environment'].update(ARENA_NORMAL_ACK_REPORT_DIR=str(root/'reports'),
    ARENA_NORMAL_ACK_RUN_NONCE=nonce,ARENA_NORMAL_ACK_SOURCE_PIN=source_pin)
assert {k for k,v in f.items() if v!=old['fixture'][k]}=={'root','build','artifact_pins','observation_environment'}
assert {k for k,v in producer.items() if v!=old['producer'][k]}=={'root','executable','nonce','source_pin'}
assert all(spec[k]==old[k] for k in spec.keys()-{'fixture','producer'})
s=run/'spec.json'
s.write_text(json.dumps(spec,indent=2,sort_keys=True)+chr(10))
os.chmod(s,0o600)
e={'status':'materialized_not_started','scope':'private first-cutoff Coordinator plus Ready/RoomStatus timing under original ordinary workload; diagnostic Lobby only',
   'formalDay35':False,'prior_formal':str(prior_run),'diagnostic_build':str(path),'diagnostic_build_sha256':sha(path),
   'runner_sha256':sha(n/'run.py'),'spec_sha256':sha(s),'root':str(root),'spec':str(s),
   'source_commit':f['source_commit'],'source_pin':source_pin}
(run/'evidence.json').write_text(json.dumps(e,indent=2)+chr(10))
(n/'active-diagnostic.json').write_text(json.dumps({'run':str(run),'spec':str(s),'root':str(root)},indent=2)+chr(10))
print(json.dumps({'run':str(run),'state':e['status'],'source_commit':e['source_commit']}),flush=True)

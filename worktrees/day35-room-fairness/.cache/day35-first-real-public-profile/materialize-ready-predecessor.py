from pathlib import Path
import copy,datetime,hashlib,json,os,secrets,socket,subprocess
C=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
M=C.parent/'day35-capacity-plan'
D=Path(__file__).parent
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
previous=json.loads((D/'active-materialization.json').read_text())
base=Path(previous['run'])
assert base.name=='actual-20261119-234009-61c8fe47'
assert sha(base/'evidence.json')=='802eed655ec168338c9a69f53db31a4f32fb6a935f3c4f142b10a73833271220'
assert sha(base/'runtime-audit-dual-splice.json')=='c512f307f7bb649abbb53106bb2b3334fde8b6466db0f3377b6a9f5f10e40526'
evidence=json.loads((base/'evidence.json').read_text())
assert sha(previous['spec'])==evidence['spec_sha256']
closed=json.loads((Path(previous['root'])/'binding-3.json').read_text())
assert closed['closed'] and not closed['cleanup_errors'] and not closed['attestation_failed']
def birth(pid):
    try:return int(Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()[19])
    except FileNotFoundError:return None
for row in list(closed['processes'])+list(closed['roles'].values()):
    assert birth(row['pid'])!=int(row['birth'])
stamp=C/'.cache/day35-create-head-apply/commit.json'
auth=json.loads(stamp.read_text())
release_ref=json.loads((C/'.cache/day35-public-release-preflight/latest-create-head-apply.json').read_text())
rp=Path(release_ref['evidence'])
assert sha(rp)==release_ref['sha256']
release=json.loads(rp.read_text())
head=auth['commit']
assert release['state']=='ordinary_passed_not_acceptance' and release['test_total']==218 and not release['test_failed']
assert release['mirror_head']==head==evidence['source_commit']
for repo in (C,M):
    assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,text=True).strip()==head
    assert not subprocess.check_output(['git','status','--porcelain'],cwd=repo).strip()
assert set(subprocess.check_output(['git','diff','--name-only',auth['base'],head],cwd=M,text=True).splitlines())==set(auth['files'])
for file,h in release['source_pins'].items():
    assert sha(M/file)==h==sha(C/file)
for file,h in release['MD_closure'].items():
    assert sha(file)==h
spec=json.loads(Path(previous['spec']).read_text())
old=copy.deepcopy(spec)
f,p=spec['fixture'],spec['producer']
B=Path(f['build'])
assert str(B)==release['build_directory']
assert f['max_run_seconds']==300 and f['storage_workers']==5 and spec['playing_workers']==16
assert len(release['ELFs'])==5
for file,h in release['ELFs'].items():
    assert sha(B/file)==h
trace_dir=C/'.cache/day35-ready-predecessor-stage'
trace_run=Path(json.loads((trace_dir/'active.json').read_text())['evidence'])
diag=json.loads(trace_run.read_text())
assert diag['state']=='private_observer_ELF_built' and not diag['formalDay35'] and diag['source_commit']==head
assert diag['clean_normal_release_sha256']==sha(rp)
for path,h in {**diag['dependencies'],**diag['link_inputs'],**diag['objects']}.items():assert sha(path)==h
V=Path(diag['view'])
for n,h in diag['ELFs'].items():assert sha(V/n)==h
assert set(diag['ELFs'])==set(release['ELFs'])|{'shared/generated/rpc.desc'}
assert sha(V/'services/lobby/ArenaLobby')!=sha(B/'services/lobby/ArenaLobby')
assert all(sha(V/n)==sha(B/n) for n in diag['ELFs'] if n!='services/lobby/ArenaLobby')
held=[]
try:
    for port in sorted(set(f['ports'].values())|{spec['operations_port']}):
        sock=socket.socket();sock.bind(('127.0.0.1',port));held.append(sock)
finally:
    for sock in held:sock.close()
suffix=secrets.token_hex(4)
timestamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')
R=D/( 'ready-predecessor-'+timestamp+'-'+suffix)
R.mkdir(mode=0o700)
root=C.parents[2]/'.cache'/('d35-public-'+suffix)
assert not root.exists()
nonce=secrets.token_hex(16)
f['artifact_pins']={
    'auth':release['ELFs']['services/auth/ArenaAuth'],
    'gateway':release['ELFs']['services/gateway/app/ArenaServer'],
    'lobby':release['ELFs']['services/lobby/ArenaLobby'],
    'room':release['ELFs']['services/room/worker/ArenaRoom'],
    'descriptor':sha(B/'shared/generated/rpc.desc')}
f['artifact_pins']['lobby']=diag['ELFs']['services/lobby/ArenaLobby']
f['build']=str(V)
p['executable']=str(V/Path(p['executable']).relative_to(B))
p['artifact_pin']=release['ELFs']['tests/lobby/arena_public_hot_producer']
pins={name:sha(M/name) for name in f['source_pins']}
f.update(root=str(root),source_pins=pins,source_commit=head)
p.update(root=str(root),source_pins=pins,nonce=nonce)
source_pin=hashlib.sha256(json.dumps({
    'commit':head,'source_pins':pins,'artifacts':f['artifact_pins'],'capacity':f['capacity_environment'],
    'fixture_typed_capacity':{'storage_workers':f['storage_workers']},
    'controller_stage_capacity':{'Playing_workers':spec['playing_workers'],'MatchJoin':2,'login':4}},
    sort_keys=True,separators=(',',':')).encode()).hexdigest()
p['source_pin']=source_pin
f['observation_environment'].update(ARENA_NORMAL_ACK_REPORT_DIR=str(root/'reports'),
    ARENA_NORMAL_ACK_RUN_NONCE=nonce,ARENA_NORMAL_ACK_SOURCE_PIN=source_pin)
for key in old['fixture'].keys()-{'root','build','artifact_pins','source_pins','source_commit','observation_environment'}:
    assert old['fixture'][key]==f[key],key
for key in old['fixture']['observation_environment'].keys()-{'ARENA_NORMAL_ACK_REPORT_DIR','ARENA_NORMAL_ACK_RUN_NONCE','ARENA_NORMAL_ACK_SOURCE_PIN'}:
    assert old['fixture']['observation_environment'][key]==f['observation_environment'][key],key
for key in old['producer'].keys()-{'root','executable','artifact_pin','source_pins','nonce','source_pin'}:
    assert old['producer'][key]==p[key],key
assert all(spec[key]==old[key] for key in spec.keys()-{'fixture','producer'})
sp=R/'spec.json'
sp.write_text(json.dumps(spec,indent=2,sort_keys=True)+'\n')
os.chmod(sp,0o600)
runner=D/'run-ready-predecessor.py'
e={'status':'materialized_not_started','scope':'private Ready predecessor and blocking head stage diagnostic with original public workload', 'formalDay35':False,'diagnostic_build_sha256':sha(trace_run),
   'spec_sha256':sha(sp),'spec':str(sp),'root':str(root),'source_commit':head,'source_pin':source_pin,'nonce':nonce,
   'release_evidence':str(rp),'release_evidence_sha256':sha(rp),'commit_evidence_sha256':sha(stamp),
   'prior_formal_run_evidence_sha256':sha(base/'evidence.json'),'runner_sha256':sha(runner)}
(R/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
(D/'active-ready-predecessor.json').write_text(json.dumps({'run':str(R),'spec':str(sp),'root':str(root)},indent=2)+'\n')
print(json.dumps({'run':str(R),'root':str(root),'source':head,'spec_sha256':sha(sp),'status':e['status']}))

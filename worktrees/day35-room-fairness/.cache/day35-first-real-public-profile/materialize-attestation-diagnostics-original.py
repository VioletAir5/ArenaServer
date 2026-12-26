from pathlib import Path
import subprocess,json,hashlib,os,secrets,datetime,socket
C=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan');D=C/'.cache/day35-first-real-public-profile';sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
active=json.loads((D/'active-materialization.json').read_text());prior=Path(active['run']);spec=json.loads(Path(active['spec']).read_text())
assert sha(prior/'evidence.json')=='cbdb27820f967ccc0e1669810346a74b6c6312bc5cf8e4ad96e7cdb08aad9646'
cleanup=prior/'manual-owned-pg-cleanup.json';assert sha(cleanup)=='d1645eefb6a9b1db5e651cabac314c5fc1381f5e8178692b3511deb5024727e5'
done=json.loads(cleanup.read_text());assert done['all_owned_processes_gone'] and done['same_birth_remaining']==[] and done['signal']=='SIGTERM'
last=json.loads((Path(active['root'])/'binding-2.json').read_text());assert not last['closed'] and last['cleanup_errors']==['launcher cleanup incomplete'] and not last['attestation_failed']
def birth(pid):
 try:return int(Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()[19])
 except FileNotFoundError:return None
for row in list(last['processes'])+list(last['roles'].values()):assert birth(row['pid'])!=int(row['birth'])
ref=json.loads((C/'.cache/day35-public-release-preflight/latest-rpc-index.json').read_text());rp=Path(ref['evidence']);assert sha(rp)==ref['sha256']=='0804ad94c40237ed0aa687ff8beeba4115053d53ba8040850990a1807d598ee5'
release=json.loads(rp.read_text());assert release['state']=='ordinary_passed_not_acceptance' and release['test_total']==195 and not release['test_failed']
head='f82e47be7bcc0ed3582a2da8a2530d2a6f5351c7'
for repo in (C,M):
 assert subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip()==head
 assert not subprocess.check_output(['git','-C',str(repo),'status','--porcelain'],text=True)
assert release['mirror_head']=='451b4fc0f8cdb8cb8261c3492f09efbf4470f232'
changed=set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',release['mirror_head'],head],text=True).splitlines())
assert changed=={'tests/lobby/'+n+'.py' for n in ['PublicCohort','PublicCohortTest','PublicFairnessController','PublicFairnessControllerTest','PublicProcessFixture','PublicProcessFixtureTest']}
pure=C/'.cache/day35-fixture-attestation-diagnostics/pure-20261118-184039/evidence.json';review=C/'.cache/day35-fixture-attestation-diagnostics/independent-source-review.json'
assert sha(pure)=='9a8e98b10c440545b72a95c6e4b542b9e9bf961eda2b23d86bf90a4c8343ac7a' and sha(review)=='ea24398784e9f0bb4e69d58c00ed7f6e95f873180b28a81be8d6581eecebb9e2'
pure_data=json.loads(pure.read_text());assert pure_data['rc']==0 and pure_data['cases']==125
for file,h in pure_data['source_pins'].items():assert sha(M/file)==h
for file,h in release['source_pins'].items():
 if file not in changed:assert sha(M/file)==h,file
assert len(release['MD_closure'])==2350
for file,h in release['MD_closure'].items():assert sha(file)==h,file
for filename,expected,names in [
 ('day35-public-storage-bootstrap/pure-20261118-180642/evidence.json','5f56ab2935ad7c0edc421d757ce3daa2c49bc3b7210ef88f843def61ec4458d5',['PublicFairnessController','PublicFairnessControllerTest']),
 ('day35-public-bootstrap-staging/pure-20261118-175119/evidence.json','2c394b6a7735d634411df84409d1791c9039d1ead996a3e649df4e63469c48a2',['PublicCohort','PublicCohortTest'])]:
 p=C/'.cache'/filename;assert sha(p)==expected
 evidence=json.loads(p.read_text());assert evidence['rc']==0
 for name in names:assert sha(M/'tests/lobby'/(name+'.py'))==evidence['source_pins']['tests/lobby/'+name+'.py']
profile=D/'source-plan-v3-storage5.json';capacity_review=C/'.cache/day35-public-storage-bootstrap-independent-review-perf.json'
assert sha(profile)=='812f179f24224f0b42280017d3d17f91923f9dd31f37e2dec9afee23b512a1b2' and sha(capacity_review)=='be4e40d5eca4180502d28867d0f4e313fa5ca2339f04e5a4b346521ee1389471'
f=spec['fixture'];p=spec['producer'];B=Path(f['build']);assert str(B)==release['build_directory'] and f['storage_workers']==5
for file,h in release['ELFs'].items():assert sha(B/file)==h,file
assert len(release['ELFs'])==5
assert f['capacity_environment']['ARENA_LOBBY_RPC_IDLE_TIMEOUT_MS']=='100' and len(f['capacity_environment'])==43 and f['max_run_seconds']==300
assert f['observation_environment']['ARENA_NORMAL_ACK_CAPTURE']=='1'
held=[]
try:
 for port in sorted(set(f['ports'].values())|{spec['operations_port']}):
  sock=socket.socket();sock.bind(('127.0.0.1',port));held.append(sock)
finally:
 for sock in held:sock.close()
old_capacity=dict(f['capacity_environment']);old_ports=dict(f['ports']);old_operations=spec['operations_port']
id=secrets.token_hex(4);stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S');R=D/('actual-'+stamp+'-'+id);R.mkdir(mode=0o700)
root=Path('/home/wzt/ArenaServer/.cache/d35-public-'+id);assert not root.exists();nonce=secrets.token_hex(16)
f.update(root=str(root),source_commit=head);pins={name:sha(M/name) for name in f['source_pins']};f['source_pins']=pins;p.update(root=str(root),source_pins=pins,nonce=nonce)
source_pin=hashlib.sha256(json.dumps({'commit':head,'source_pins':pins,'artifacts':f['artifact_pins'],'capacity':f['capacity_environment'],'fixture_typed_capacity':{'storage_workers':f['storage_workers']}},sort_keys=True,separators=(',',':')).encode()).hexdigest()
p['source_pin']=source_pin;f['observation_environment'].update(ARENA_NORMAL_ACK_REPORT_DIR=str(root/'reports'),ARENA_NORMAL_ACK_RUN_NONCE=nonce,ARENA_NORMAL_ACK_SOURCE_PIN=source_pin)
assert f['capacity_environment']==old_capacity and f['ports']==old_ports and spec['operations_port']==old_operations and f['max_run_seconds']==300
sp=R/'spec.json';sp.write_text(json.dumps(spec,indent=2,sort_keys=True)+'\n');os.chmod(sp,0o600)
e={'status':'materialized_not_started','scope':'eighth realpublic ordinary nofault; diagnostic-only fixture change; same SQL5/login4/Playing32/Join2; strict original hardgates unchanged','profile_sha256':sha(profile),'spec_sha256':sha(sp),'spec':str(sp),'root':str(root),'source_commit':head,'source_pin':source_pin,'source_pin_count':len(pins),'release_evidence':str(rp),'release_evidence_sha256':sha(rp),'native_rebind':'Release195 exact5ELFs and2350MD unchanged; only6testedPython files differ from451','driver_pure_evidence':{'path':str(pure),'sha256':sha(pure)},'independent_fixture_review':{'path':str(review),'sha256':sha(review)},'driver_stage_bounds':{'login':4,'Playing':32,'MatchJoin':2},'fixture_typed_capacity':{'storage_workers':5},'independent_capacity_review':{'path':str(capacity_review),'sha256':sha(capacity_review)},'prior_failed_startup_original_evidence_preserved':{'path':str(prior/'evidence.json'),'sha256':sha(prior/'evidence.json'),'manual_normal_cleanup_sha256':sha(cleanup)},'nonce':nonce}
(R/'evidence.json').write_text(json.dumps(e,indent=2)+'\n');(D/'active-materialization.json').write_text(json.dumps({'run':str(R),'spec':str(sp),'root':str(root)},indent=2)+'\n')
print(json.dumps({'run':str(R),'root':str(root),'source':head,'spec_sha256':sha(sp),'status':e['status']}),flush=True)

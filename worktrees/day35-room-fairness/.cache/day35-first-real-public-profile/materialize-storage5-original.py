from pathlib import Path
import subprocess,json,hashlib,os,secrets,datetime,socket
C=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan');D=C/'.cache/day35-first-real-public-profile';sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();active=json.loads((D/'active-materialization.json').read_text());spec=json.loads(Path(active['spec']).read_text());last=json.loads((Path(active['root'])/'binding-3.json').read_text());assert last['closed'] and not last['cleanup_errors'] and not last['attestation_failed']
def birth(pid):
 try:return int(Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()[19])
 except FileNotFoundError:return None
for row in list(last['processes'])+list(last['roles'].values()):assert birth(row['pid'])!=int(row['birth'])
ref=json.loads((C/'.cache/day35-public-release-preflight/latest-rpc-index.json').read_text());rp=Path(ref['evidence']);assert sha(rp)==ref['sha256'];release=json.loads(rp.read_text());assert release['state']=='ordinary_passed_not_acceptance' and release['test_total']==195 and not release['test_failed'];head=subprocess.check_output(['git','-C',str(M),'rev-parse','HEAD'],text=True).strip();assert head=='b387963a800c5cf0ac2f8c8f3fed2cc9dda49013'==subprocess.check_output(['git','-C',str(C),'rev-parse','HEAD'],text=True).strip() and release['mirror_head']=='451b4fc0f8cdb8cb8261c3492f09efbf4470f232'
changed=set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',release['mirror_head'],head],text=True).splitlines());assert changed=={'tests/lobby/'+n+'.py' for n in ['PublicCohort','PublicCohortTest','PublicFairnessController','PublicFairnessControllerTest','PublicProcessFixture','PublicProcessFixtureTest']}
pure_ref=json.loads((C/'.cache/day35-public-storage-bootstrap/latest-green.json').read_text());assert sha(pure_ref['evidence'])==pure_ref['sha256']=='5f56ab2935ad7c0edc421d757ce3daa2c49bc3b7210ef88f843def61ec4458d5';pure=json.loads(Path(pure_ref['evidence']).read_text());assert pure['rc']==0
for file,h in pure['source_pins'].items():assert sha(M/file)==h
for repo in [C,M]:assert not subprocess.check_output(['git','-C',str(repo),'status','--porcelain'],text=True)
for file,h in release['source_pins'].items():
 if file not in changed:assert sha(M/file)==h,file
for file,h in release['MD_closure'].items():assert sha(file)==h,file
profile=D/'source-plan-v3-storage5.json';review=C/'.cache/day35-public-storage-bootstrap-independent-review-perf.json';assert sha(profile)=='812f179f24224f0b42280017d3d17f91923f9dd31f37e2dec9afee23b512a1b2' and sha(review)=='be4e40d5eca4180502d28867d0f4e313fa5ca2339f04e5a4b346521ee1389471'
prior_pure=json.loads((C/'.cache/day35-public-bootstrap-staging/pure-20261118-175119/evidence.json').read_text())
for name in ['tests/lobby/PublicCohort.py','tests/lobby/PublicCohortTest.py']:assert sha(M/name)==prior_pure['source_pins'][name]
f=spec['fixture'];f['storage_workers']=5;p=spec['producer'];B=Path(f['build']);assert B==Path(release['build_directory'])
for file,h in release['ELFs'].items():assert sha(B/file)==h,file
f['artifact_pins']={'auth':release['ELFs']['services/auth/ArenaAuth'],'gateway':release['ELFs']['services/gateway/app/ArenaServer'],'lobby':release['ELFs']['services/lobby/ArenaLobby'],'room':release['ELFs']['services/room/worker/ArenaRoom'],'descriptor':sha(B/'shared/generated/rpc.desc')};p['artifact_pin']=release['ELFs']['tests/lobby/arena_public_hot_producer']
assert f['capacity_environment']['ARENA_LOBBY_RPC_IDLE_TIMEOUT_MS']=='100' and f['max_run_seconds']==300
held=[]
try:
 for port in sorted(set(f['ports'].values())|{spec['operations_port']}):
  sock=socket.socket();sock.bind(('127.0.0.1',port));held.append(sock)
finally:
 for sock in held:sock.close()
id=secrets.token_hex(4);stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S');R=D/('actual-'+stamp+'-'+id);R.mkdir(mode=0o700);root=Path('/home/wzt/ArenaServer/.cache/d35-public-'+id);assert not root.exists();nonce=secrets.token_hex(16);f.update(root=str(root),source_commit=head);pins={name:sha(M/name) for name in f['source_pins']};f['source_pins']=pins;p.update(root=str(root),source_pins=pins,nonce=nonce)
source_pin=hashlib.sha256(json.dumps({'commit':head,'source_pins':pins,'artifacts':f['artifact_pins'],'capacity':f['capacity_environment'],'fixture_typed_capacity':{'storage_workers':f['storage_workers']}},sort_keys=True,separators=(',',':')).encode()).hexdigest();p['source_pin']=source_pin;f['observation_environment'].update(ARENA_NORMAL_ACK_REPORT_DIR=str(root/'reports'),ARENA_NORMAL_ACK_RUN_NONCE=nonce,ARENA_NORMAL_ACK_SOURCE_PIN=source_pin)
sp=R/'spec.json';sp.write_text(json.dumps(spec,indent=2,sort_keys=True)+'\n');os.chmod(sp,0o600);e={'status':'materialized_not_started','scope':'seventh real public nofault; typedSQL5 reserveshealth1 withlogin4/Playing32/Join2; originalcapacityenv43 andhardgates unchanged. OriginalTTL100/2002/1001/6M/1.2M/windows/gates unchanged','profile_sha256':sha(profile),'spec_sha256':sha(sp),'spec':str(sp),'root':str(root),'source_commit':head,'source_pin':source_pin,'source_pin_count':len(pins),'release_evidence':str(rp),'release_evidence_sha256':sha(rp),'native_rebind':'Release195exact5ELFs andfullMD unchanged; only6testedPythonhelperfiles differ from451releasehead','driver_pure_evidence':pure_ref,'driver_stage_bounds':{'login':4,'Playing':32,'MatchJoin':2},'fixture_typed_capacity':{'storage_workers':5},'independent_capacity_review':{'path':str(review),'sha256':sha(review)},'nonce':nonce};(R/'evidence.json').write_text(json.dumps(e,indent=2)+'\n');(D/'active-materialization.json').write_text(json.dumps({'run':str(R),'spec':str(sp),'root':str(root)},indent=2)+'\n');print(json.dumps({'run':str(R),'root':str(root),'source':head,'spec_sha256':sha(sp),'status':e['status']}),flush=True)

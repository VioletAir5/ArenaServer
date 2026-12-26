from pathlib import Path
import subprocess,json,hashlib,os,secrets,datetime,socket
C=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan');D=C/'.cache/day35-first-real-public-profile';sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
active=json.loads((D/'active-materialization.json').read_text());prior=Path(active['run']);spec=json.loads(Path(active['spec']).read_text())
assert sha(prior/'evidence.json')=='995a12f24599cad09307e8ac0a9b8e72eed237aadeb47e32d5266054b1460b1f'
audit=prior/'runtime-audit-splice.json';assert sha(audit)=='a0fb0b26da0b236306200861b937e36d41f973aaff8ba44c2d0c73a14d428250'
last=json.loads((Path(active['root'])/'binding-3.json').read_text());assert last['closed'] and not last['cleanup_errors'] and not last['attestation_failed']
def birth(pid):
 try:return int(Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()[19])
 except FileNotFoundError:return None
for row in list(last['processes'])+list(last['roles'].values()):assert birth(row['pid'])!=int(row['birth'])
ref=json.loads((C/'.cache/day35-public-release-preflight/latest-cutoff-sharing.json').read_text());rp=Path(ref['evidence']);assert sha(rp)==ref['sha256'];release=json.loads(rp.read_text())
assert release['state']=='ordinary_passed_not_acceptance' and release['test_total']==215 and not release['test_failed']
candidate=json.loads((C/'.cache/day35-create-turn/commit.json').read_text())
rpc=json.loads((C/'.cache/day35-rpc-reuse/commit.json').read_text())
fixture_validation=C/'.cache/day35-fixture-start-snapshot/commit.json'
fixture_stamp=json.loads(fixture_validation.read_text())
ready_stamp=json.loads((C/'.cache/day35-ready-in-batch/commit.json').read_text())
cutoff_stamp=json.loads((C/'.cache/day35-cutoff-cpu/commit.json').read_text())
playing_config=json.loads((C/'.cache/day35-setup-playing-cap/commit.json').read_text())
dispatch_rollback=json.loads((C/'.cache/day35-ready-dispatch/rollback.json').read_text())
prefetch=json.loads((C/'.cache/day35-ticket-prefetch/commit.json').read_text())
batch_config=json.loads((C/'.cache/day35-coordinator-batch/commit.json').read_text())
head_candidate=json.loads((C/'.cache/day35-room-head-bypass/commit.json').read_text())
late_ready=json.loads((C/'.cache/day35-ready-prerequisite-apply/commit.json').read_text())
queue_apply=json.loads((C/'.cache/day35-closed-apply-queue/commit.json').read_text())
status_batch=json.loads((C/'.cache/day35-match-status-batch/commit.json').read_text())
room_index=json.loads((C/'.cache/day35-domain-only-room-index/commit.json').read_text())
sharing_stamp=C/'.cache/day35-cutoff-sharing/commit.json'
sharing=json.loads(sharing_stamp.read_text())
head=sharing['commit']
assert sharing['debug_total']==298 and sharing['focused_repetitions']==20 and sharing['old_regression_failed_at_durable_cutoff_assertion']
assert set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',room_index['commit'],head],text=True).splitlines())==set(sharing['files'])
sharing_pins={file:sha(M/file) for file in sharing['files']}
assert all(sha(C/file)==h for file,h in sharing_pins.items())
diagnostic=D/'ready-tail-20261119-221637-2a5e18be'
diag_audit=diagnostic/'runtime-audit-splice.json'
assert sha(diag_audit)=='0053140b30c39ca75647dd8e52cc9e9e0df52a442df8d81cb80c475661f3119b'
diag_state=json.loads(diag_audit.read_text())
assert diag_state['fixture_closed'] and diag_state['all_known_owned_births_gone']
assert room_index['base']==status_batch['commit'] and sha(room_index['evidence'])==room_index['evidence_sha256']
assert json.loads(Path(room_index['evidence']).read_text())['state']=='baseline_red_candidate_passed'
idx_names=set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',room_index['base'],room_index['commit']],text=True).splitlines())
assert idx_names==set(room_index['source_pins'])=={'services/lobby/include/lobby/RoomDirectory.h','services/lobby/src/RoomDirectory.cpp','services/lobby/src/RoomMigration.cpp','services/lobby/src/LobbyAuthority.cpp','tests/lobby/LobbyAuthorityTest.cpp'}
assert all(sha(M/file)==sharing_pins.get(file,h) and hashlib.sha256(subprocess.check_output(['git','-C',str(M),'show',room_index['commit']+':'+file])).hexdigest()==h for file,h in room_index['source_pins'].items())
current_index_pins={**room_index['source_pins'],**sharing_pins}
assert status_batch['base']==queue_apply['commit'] and sha(status_batch['evidence'])==status_batch['evidence_sha256']
assert json.loads(Path(status_batch['evidence']).read_text())['state']=='baseline_red_candidate_passed'
batch_names=set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',status_batch['base'],status_batch['commit']],text=True).splitlines())
assert batch_names==set(status_batch['source_pins'])=={'services/lobby/include/lobby/LobbyAuthority.h','services/lobby/src/LobbyAuthority.cpp','services/lobby/src/LobbyService.cpp','tests/lobby/LobbyServiceTest.cpp'}
for file,h in status_batch['source_pins'].items():
 original=subprocess.check_output(['git','-C',str(M),'show',status_batch['commit']+':'+file])
 assert hashlib.sha256(original).hexdigest()==h
 assert sha(M/file)==current_index_pins.get(file,h)
assert queue_apply['base']==late_ready['commit'] and sha(queue_apply['evidence'])==queue_apply['evidence_sha256']
assert json.loads(Path(queue_apply['evidence']).read_text())['state']=='baseline_red_candidate_passed'
queue_names=set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',queue_apply['base'],queue_apply['commit']],text=True).splitlines())
assert queue_names==set(queue_apply['source_pins'])=={'services/lobby/src/LobbyAuthority.cpp','tests/lobby/LobbyAuthorityTest.cpp'}
for file,h in queue_apply['source_pins'].items():
 original=subprocess.check_output(['git','-C',str(M),'show',queue_apply['commit']+':'+file])
 assert hashlib.sha256(original).hexdigest()==h
 assert sha(M/file)==current_index_pins.get(file,status_batch['source_pins'].get(file,h))
assert late_ready['base']==head_candidate['commit'] and sha(late_ready['evidence'])==late_ready['evidence_sha256']
assert json.loads(Path(late_ready['evidence']).read_text())['state']=='baseline_red_candidate_passed'
late_names=set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',late_ready['base'],late_ready['commit']],text=True).splitlines())
assert late_names==set(late_ready['source_pins'])=={'services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp'}
assert all(sha(M/file)==h for file,h in late_ready['source_pins'].items())
assert head_candidate['base']==batch_config['commit'] and sha(head_candidate['evidence'])==head_candidate['evidence_sha256']
assert json.loads(Path(head_candidate['evidence']).read_text())['state']=='baseline_red_candidate_passed'
change_names=set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',head_candidate['base'],head_candidate['commit']],text=True).splitlines())
assert change_names==set(head_candidate['source_pins'])=={'services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp'}
for file,h in head_candidate['source_pins'].items():
 original=subprocess.check_output(['git','-C',str(M),'show',head_candidate['commit']+':'+file])
 assert hashlib.sha256(original).hexdigest()==h
current_lobby_pins={**batch_config['source_pins'],**head_candidate['source_pins'],**late_ready['source_pins'],**queue_apply['source_pins'],**status_batch['source_pins'],**current_index_pins}
assert batch_config['base']==prefetch['commit'] and sha(batch_config['evidence'])==batch_config['evidence_sha256']
assert json.loads(Path(batch_config['evidence']).read_text())['state']=='ordinary_passed'
assert set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',batch_config['base'],batch_config['commit']],text=True).splitlines())==set(batch_config['source_pins'])
for file,h in batch_config['source_pins'].items():
 original=subprocess.check_output(['git','-C',str(M),'show',batch_config['commit']+':'+file])
 assert hashlib.sha256(original).hexdigest()==h
 assert sha(M/file)==current_lobby_pins[file]
assert prefetch['base']==playing_config['commit'] and sha(prefetch['evidence'])==prefetch['evidence_sha256']
assert json.loads(Path(prefetch['evidence']).read_text())['state']=='baseline_red_candidate_passed'
assert set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',prefetch['base'],prefetch['commit']],text=True).splitlines())==set(prefetch['source_pins'])
for file,h in prefetch['source_pins'].items():
 original=subprocess.check_output(['git','-C',str(M),'show',prefetch['commit']+':'+file])
 assert hashlib.sha256(original).hexdigest()==h
 assert sha(M/file)==current_lobby_pins.get(file,h)
assert sha(D/'actual-20261119-194127-2b1c29d0/ticket-id-range-audit.json')=='72fd11361e2db216250ebf2db680b3aaead399c1cbd2e0cdcb8b687df9d30b89'
assert playing_config['base']==dispatch_rollback['revert_commit'] and cutoff_stamp['commit']==dispatch_rollback['byte_identical_source_commit']
for commit in (playing_config['base'],cutoff_stamp['commit']):
 assert subprocess.check_output(['git','-C',str(M),'rev-parse',commit+'^{tree}'],text=True).strip()==dispatch_rollback['tree']
assert sha(playing_config['evidence'])==playing_config['evidence_sha256'] and playing_config['pure_cases']==172
assert set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',playing_config['base'],playing_config['commit']],text=True).splitlines())==set(playing_config['source_pins'])
assert all(sha(M/file)==h for file,h in playing_config['source_pins'].items())
assert cutoff_stamp['base']==ready_stamp['commit'] and sha(cutoff_stamp['evidence'])==cutoff_stamp['evidence_sha256']
assert json.loads(Path(cutoff_stamp['evidence']).read_text())['state']=='ordinary_passed'
assert set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',cutoff_stamp['base'],cutoff_stamp['commit']],text=True).splitlines())==set(cutoff_stamp['source_pins'])
for file,h in cutoff_stamp['source_pins'].items():
 original=subprocess.check_output(['git','-C',str(M),'show',cutoff_stamp['commit']+':'+file])
 assert hashlib.sha256(original).hexdigest()==h
 assert sha(M/file)==current_index_pins.get(file,status_batch['source_pins'].get(file,queue_apply['source_pins'].get(file,h)))
rollback=json.loads((C/'.cache/day35-ready-turn/rollback.json').read_text())
assert ready_stamp['base']==rollback['revert_commit'] and fixture_stamp['commit']==rollback['byte_identical_source_commit']
for commit in (ready_stamp['base'],fixture_stamp['commit']):
 assert subprocess.check_output(['git','-C',str(M),'rev-parse',commit+'^{tree}'],text=True).strip()==rollback['tree']
assert sha(ready_stamp['evidence'])==ready_stamp['evidence_sha256']
assert json.loads(Path(ready_stamp['evidence']).read_text())['state']=='ordinary_passed'
assert set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',ready_stamp['base'],ready_stamp['commit']],text=True).splitlines())==set(ready_stamp['source_pins'])
for file,h in ready_stamp['source_pins'].items():
 original=subprocess.check_output(['git','-C',str(M),'show',ready_stamp['commit']+':'+file])
 assert hashlib.sha256(original).hexdigest()==h
 assert sha(M/file)==current_lobby_pins.get(file,h)
assert sha(fixture_validation)=='16031b4f0135d12abc5f51fb1077844310d1f1fba8d381c708e9b362c6423203' and fixture_stamp['ordinary_cases']==170
assert fixture_stamp['base']==rpc['commit']
assert set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',rpc['commit'],fixture_stamp['commit']],text=True).splitlines())==set(fixture_stamp['source_pins'])
assert all(sha(M/file)==h for file,h in fixture_stamp['source_pins'].items())
assert rpc['base']==candidate['commit'] and sha(rpc['evidence'])==rpc['evidence_sha256']
rpc_check=json.loads(Path(rpc['evidence']).read_text());assert rpc_check['status']=='passed'
assert set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',rpc['base'],rpc['commit']],text=True).splitlines())==set(rpc['source_pins'])
assert all(sha(M/file)==h for file,h in rpc['source_pins'].items())
assert release['mirror_head']==head
for repo in (C,M):
 assert subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip()==head
 assert not subprocess.check_output(['git','-C',str(repo),'status','--porcelain'],text=True)
for file,h in release['source_pins'].items():assert sha(M/file)==h and sha(C/file)==h,file
for file,h in release['MD_closure'].items():assert sha(file)==h,file
ordinary=C/'.cache/day35-journal-unchanged-puts/normal-v2-20261119-162517/evidence.json';review=C/'.cache/day35-journal-unchanged-puts/independent-source-review-v2.json'
assert sha(ordinary)=='1c27c29f7634bf03173cb5b5a4e3363309c68133ddfa21349cdc86eed1459c1e' and sha(review)=='e5ea146cc62616cff17dd20bbac49f04001a1a8083989462be28b8500c96a77d'
ordinary_data=json.loads(ordinary.read_text());assert ordinary_data['cases']==341 and not ordinary_data['failed'] and ordinary_data['state']=='ordinary_passed_not_acceptance'

pure=C/'.cache/day35-fixture-attestation-diagnostics/pure-20261118-184039/evidence.json';assert sha(pure)=='9a8e98b10c440545b72a95c6e4b542b9e9bf961eda2b23d86bf90a4c8343ac7a';pure_data=json.loads(pure.read_text());assert pure_data['rc']==0 and pure_data['cases']==125
current_commit=json.loads((C/'.cache/day35-wal-value-splice/commit.json').read_text());assert current_commit['commit']==candidate['base'] and sha(current_commit['evidence'])==current_commit['evidence_sha256']
current_ordinary=json.loads(Path(current_commit['evidence']).read_text());assert current_ordinary['total_cpp']==344 and current_ordinary['python_reader_cases']==4 and current_ordinary['state']=='ordinary_passed_not_day35'
assert set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',current_commit['previous'],candidate['base']],text=True).splitlines())==set(current_ordinary['final_source_pins'])
for file,h in current_ordinary['final_source_pins'].items():
 original=subprocess.check_output(['git','-C',str(M),'show',current_commit['commit']+':'+file])
 assert hashlib.sha256(original).hexdigest()==h
 assert sha(M/file)==current_index_pins.get(file,status_batch['source_pins'].get(file,queue_apply['source_pins'].get(file,cutoff_stamp['source_pins'].get(file,h))))

assert candidate['base']==current_commit['commit'] and sha(candidate['evidence'])==candidate['evidence_sha256']
tested=json.loads(Path(candidate['evidence']).read_text());assert tested['state']=='baseline_red_candidate_passed'
assert set(subprocess.check_output(['git','-C',str(M),'diff','--name-only',candidate['base'],candidate['commit']],text=True).splitlines())==set(candidate['source_pins'])
for file,h in candidate['source_pins'].items():
    original=subprocess.check_output(['git','-C',str(M),'show',candidate['commit']+':'+file])
    assert hashlib.sha256(original).hexdigest()==h
    assert sha(M/file)==current_lobby_pins.get(file,ready_stamp['source_pins'].get(file,h))
for file,h in pure_data['source_pins'].items():
 if file in fixture_stamp['source_pins']:
  original=subprocess.check_output(['git','-C',str(M),'show',rpc['commit']+':'+file])
  assert hashlib.sha256(original).hexdigest()==h
 else:
  assert sha(M/file)==h
profile=D/'source-plan-v3-storage5.json';capacity_review=C/'.cache/day35-public-storage-bootstrap-independent-review-perf.json'
assert sha(profile)=='812f179f24224f0b42280017d3d17f91923f9dd31f37e2dec9afee23b512a1b2' and sha(capacity_review)=='be4e40d5eca4180502d28867d0f4e313fa5ca2339f04e5a4b346521ee1389471'
assert spec['playing_workers']==playing_config['chosen_setup_workers']==16
f=spec['fixture'];p=spec['producer'];B=Path(f['build']);assert str(B)==release['build_directory'] and f['storage_workers']==5
for file,h in release['ELFs'].items():assert sha(B/file)==h,file
assert len(release['ELFs'])==5
assert f['capacity_environment']['ARENA_LOBBY_RPC_IDLE_TIMEOUT_MS']=='100' and len(f['capacity_environment'])==43 and f['max_run_seconds']==300
held=[]
try:
 for port in sorted(set(f['ports'].values())|{spec['operations_port']}):
  sock=socket.socket();sock.bind(('127.0.0.1',port));held.append(sock)
finally:
 for sock in held:sock.close()
old_capacity=dict(f['capacity_environment']);old_ports=dict(f['ports']);old_operations=spec['operations_port']
profile_workers=json.loads(old_capacity['ARENA_ROOM_WORKER_PROFILES'])
assert len(profile_workers)==2 and all(worker['maxInflight']==64 for worker in profile_workers)
assert old_capacity['ARENA_LOBBY_ROOM_COMMANDS']=='512' and old_capacity['ARENA_LOBBY_COORDINATOR_DATA_BYTES']==str(256*1024*1024)
batch_variable='ARENA_LOBBY_COORDINATOR_BATCH'
assert batch_variable not in old_capacity and batch_config['default_batch_in_fixture']==128
assert len(f['capacity_environment'])==43
reference_dir=D/'actual-20261119-195508-8421094d'
reference=reference_dir/'spec.json'
assert sha(reference)=='42377d3c6888353f5ebca8ce50fd9135c38c2fe1651d4a8bce4a2787f6d890ae'
reference_spec=json.loads(reference.read_text())
assert reference_spec['playing_workers']==spec['playing_workers']
assert f['capacity_environment']==reference_spec['fixture']['capacity_environment']
id=secrets.token_hex(4);stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S');R=D/('actual-'+stamp+'-'+id);R.mkdir(mode=0o700)
root=Path('/home/wzt/ArenaServer/.cache/d35-public-'+id);assert not root.exists();nonce=secrets.token_hex(16)
f['artifact_pins']={'auth':release['ELFs']['services/auth/ArenaAuth'],'gateway':release['ELFs']['services/gateway/app/ArenaServer'],'lobby':release['ELFs']['services/lobby/ArenaLobby'],'room':release['ELFs']['services/room/worker/ArenaRoom'],'descriptor':sha(B/'shared/generated/rpc.desc')};p['artifact_pin']=release['ELFs']['tests/lobby/arena_public_hot_producer']
f.update(root=str(root),source_commit=head);pins={name:sha(M/name) for name in set(f['source_pins'])|{'tests/lobby/PublicFairnessController.py'}};f['source_pins']=pins;p.update(root=str(root),source_pins=pins,nonce=nonce)
source_pin=hashlib.sha256(json.dumps({'commit':head,'source_pins':pins,'artifacts':f['artifact_pins'],'capacity':f['capacity_environment'],'fixture_typed_capacity':{'storage_workers':f['storage_workers']},'controller_stage_capacity':{'Playing_workers':spec['playing_workers'],'MatchJoin':2,'login':4}},sort_keys=True,separators=(',',':')).encode()).hexdigest()
p['source_pin']=source_pin;f['observation_environment'].update(ARENA_NORMAL_ACK_REPORT_DIR=str(root/'reports'),ARENA_NORMAL_ACK_RUN_NONCE=nonce,ARENA_NORMAL_ACK_SOURCE_PIN=source_pin)
assert f['capacity_environment']==old_capacity and f['ports']==old_ports and spec['operations_port']==old_operations and f['max_run_seconds']==300
sp=R/'spec.json';sp.write_text(json.dumps(spec,indent=2,sort_keys=True)+'\n');os.chmod(sp,0o600)
runner=D/'run-actual-lobby-threads.py'
e={'status':'materialized_not_started','scope':'twenty-sixth normal no-fault public run; due cutoff sharing with disjoint Apply, B128 and Playing16','ready_turn_evidence':ready_stamp['evidence_sha256'],'cutoff_evidence':cutoff_stamp['evidence_sha256'],'playing_capacity_evidence':playing_config['evidence_sha256'],'ticket_prefetch_evidence':prefetch['evidence_sha256'],'coordinator_batch_evidence':batch_config['evidence_sha256'],'room_head_candidate_evidence':head_candidate['evidence_sha256'],'late_ready_candidate_evidence':late_ready['evidence_sha256'],'queue_apply_candidate_evidence':queue_apply['evidence_sha256'],'match_status_batch_evidence':status_batch['evidence_sha256'],'room_index_evidence':room_index['evidence_sha256'],'cutoff_sharing_evidence':sha(sharing_stamp),'ready_diagnosis_audit_sha256':sha(diag_audit),'profile_sha256':sha(profile),'spec_sha256':sha(sp),'spec':str(sp),'root':str(root),'source_commit':head,'source_pin':source_pin,'source_pin_count':len(pins),'release_evidence':str(rp),'release_evidence_sha256':sha(rp),'ordinary341_evidence_sha256':sha(ordinary),'independent_WAL_review_sha256':sha(review),'native_rebind':'fresh uninstrumented Release ARTIFACTS and dependency closure pinned','create_turn_normal_evidence':candidate['evidence_sha256'],'rpc_peek_normal_evidence':rpc['evidence_sha256'],'fixture_snapshot_evidence':sha(fixture_validation),'driver_pure_evidence':{'path':str(pure),'sha256':sha(pure)},'driver_stage_bounds':{'login':4,'Playing':16,'MatchJoin':2},'fixture_typed_capacity':{'storage_workers':5},'independent_capacity_review':{'path':str(capacity_review),'sha256':sha(capacity_review)},'prior_failed_setup_evidence_preserved':{'path':str(prior/'evidence.json'),'sha256':sha(prior/'evidence.json'),'source_audit_sha256':sha(audit)},'ordinary344_evidence_sha256':current_commit['evidence_sha256'],'runner_sha256':sha(runner),'nonce':nonce}
(R/'evidence.json').write_text(json.dumps(e,indent=2)+'\n');(D/'active-materialization.json').write_text(json.dumps({'run':str(R),'spec':str(sp),'root':str(root)},indent=2)+'\n')
print(json.dumps({'run':str(R),'root':str(root),'source':head,'spec_sha256':sha(sp),'status':e['status']}),flush=True)

from pathlib import Path
import subprocess,json,hashlib,os,secrets,datetime,socket
C=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan');D=C/'.cache/day35-first-real-public-profile';sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();active=json.loads((D/'active-materialization.json').read_text());spec=json.loads(Path(active['spec']).read_text());last=json.loads((Path(active['root'])/'binding-3.json').read_text());assert last['closed'] and not last['cleanup_errors'] and not last['attestation_failed']
def birth(pid):
 try:return int(Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()[19])
 except FileNotFoundError:return None
for row in list(last['processes'])+list(last['roles'].values()):assert birth(row['pid'])!=int(row['birth'])
ref=json.loads((C/'.cache/day35-public-release-preflight/latest-rpc-index.json').read_text());rp=Path(ref['evidence']);assert sha(rp)==ref['sha256'];release=json.loads(rp.read_text());assert release['state']=='ordinary_passed_not_acceptance' and release['test_total']==195 and not release['test_failed'];head=subprocess.check_output(['git','-C',str(M),'rev-parse','HEAD'],text=True).strip();assert head=='451b4fc0f8cdb8cb8261c3492f09efbf4470f232'==release['mirror_head']==subprocess.check_output(['git','-C',str(C),'rev-parse','HEAD'],text=True).strip()
for repo in [C,M]:assert not subprocess.check_output(['git','-C',str(repo),'status','--porcelain'],text=True)
for file,h in release['source_pins'].items():assert sha(M/file)==h,file
for file,h in release['MD_closure'].items():assert sha(file)==h,file
f=spec['fixture'];p=spec['producer'];B=Path(f['build']);assert B==Path(release['build_directory'])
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
source_pin=hashlib.sha256(json.dumps({'commit':head,'source_pins':pins,'artifacts':f['artifact_pins'],'capacity':f['capacity_environment']},sort_keys=True,separators=(',',':')).encode()).hexdigest();p['source_pin']=source_pin;f['observation_environment'].update(ARENA_NORMAL_ACK_REPORT_DIR=str(root/'reports'),ARENA_NORMAL_ACK_RUN_NONCE=nonce,ARENA_NORMAL_ACK_SOURCE_PIN=source_pin)
sp=R/'spec.json';sp.write_text(json.dumps(spec,indent=2,sort_keys=True)+'\n');os.chmod(sp,0o600);e={'status':'materialized_not_started','scope':'fifth real public nofault; testedminimalRPCcachefix andreceipt/heartbeatindexes. OriginalTTL100/2002/1001/6M/1.2M/windows/gates unchanged','profile_sha256':sha(D/'source-plan-v2.json'),'spec_sha256':sha(sp),'spec':str(sp),'root':str(root),'source_commit':head,'source_pin':source_pin,'source_pin_count':len(pins),'release_evidence':str(rp),'release_evidence_sha256':sha(rp),'native_rebind':'freshMDrefreshed5ReleaseELFs +195ordinary; matchingalltrackedsource/completeMDclosure','nonce':nonce};(R/'evidence.json').write_text(json.dumps(e,indent=2)+'\n');(D/'active-materialization.json').write_text(json.dumps({'run':str(R),'spec':str(sp),'root':str(root)},indent=2)+'\n');print(json.dumps({'run':str(R),'root':str(root),'source':head,'spec_sha256':sha(sp),'status':e['status']}),flush=True)

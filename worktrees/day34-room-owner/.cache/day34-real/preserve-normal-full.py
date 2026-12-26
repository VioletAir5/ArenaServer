from pathlib import Path
import hashlib,json,time
root=Path.cwd();out=root/'.cache/day34-real/normal-full-20261104-133258';e=json.loads((out/'evidence.json').read_text())
assert e['actual']==1068 and e['sources_unchanged'] and e['binaries_unchanged']
audits={}
for kind,name in [('migration','room-migration-process-report.json'),('fault','room-migration-fault-report.json'),('restart','service-restart-report.json')]:
 report=out/'reports/lobby'/name;d=json.loads(report.read_text());assert d['passed'];target=out/'preserved'/kind;files=[]
 for key in ['logs','replay_directory']:
  if key not in d:continue
  source=Path(d[key]);assert source.is_dir(),str(source)
  for p in sorted(source.rglob('*')):
   if not p.is_file():continue
   dest=target/key/p.relative_to(source);dest.parent.mkdir(parents=True,exist_ok=True);data=p.read_bytes();dest.write_bytes(data);digest=hashlib.sha256(data).hexdigest();assert hashlib.sha256(dest.read_bytes()).hexdigest()==digest
   files.append(dict(source=str(p),copy=str(dest.relative_to(out)),sha256=digest))
 checked=0
 for entry in d.get('replay_verified',[]):
  for key,hkey in [('file','sha256'),('verification','verification_sha256')]:
   p=target/'replay_directory'/entry[key];assert hashlib.sha256(p.read_bytes()).hexdigest()==entry[hkey];checked+=1
 audits[kind]=dict(report=str(report.relative_to(out)),files=files,file_count=len(files),verified_replay_files=checked,requested_rooms=d.get('requested_rooms'),latency=d.get('latency'),lost=d.get('lost_controls'),double_applied=d.get('duplicated_applications'),parent_fd_before=d.get('parent_fd_baseline'),parent_fd_after=d.get('parent_fd_final',d.get('parent_fd_after_report_validation')),forced_kills=d.get('forced_kills'),remaining_pids=d.get('remaining_owned_pids',d.get('remaining_owned_processes')))
 for p in (root/'build/tests/lobby').glob('room-migration-fault-report.phases.*') if kind=='fault' else []:
  dest=target/p.name;dest.write_bytes(p.read_bytes());audits[kind].setdefault('phase_artifacts',[]).append(str(dest.relative_to(out)))
assert audits['migration']['verified_replay_files']==2000
assert audits['fault']['verified_replay_files']==26
audit=dict(passed=True,suite_accepted=e['accepted'],created_unix=time.time(),scope='Immutable report, log and full archive preservation for completed normal1068 suite',gates=audits)
(out/'preservation-audit.json').write_text(json.dumps(audit,indent=2)+'\n')
print(json.dumps({k:{n:v for n,v in d.items() if n!='files'} for k,d in audits.items()},indent=2))
p=Path('/home/wzt/ArenaServer/.cache/64day-progress.json');state=json.loads(p.read_text());a=state['active_work'];a['full_normal'].update(status='passed' if e['accepted'] else 'failed',live=False,evidence=str(out/'evidence.json'),preservation=str(out/'preservation-audit.json'),actual=e['actual'],elapsed_seconds=e['elapsed_seconds'],sources_unchanged=e['sources_unchanged'],binaries_unchanged=e['binaries_unchanged'],failed=e['failed'])
a['day34_remaining']=['finaldiffreview/commit/push/Mainintegration/graphsync'];state['updated_unix_ns']=time.time_ns();p.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n')

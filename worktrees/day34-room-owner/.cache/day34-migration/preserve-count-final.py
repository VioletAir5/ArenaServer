from pathlib import Path
import json,hashlib,shutil,time
root=Path.cwd();out=root/'.cache/day34-migration/real-count1000-20261104-112942';d=json.loads((out/'report.json').read_text());dest=out/'preserved';dest.mkdir(exist_ok=True);files=[]
for key in ['logs','replay_directory']:
 source=Path(d[key]);target=dest/key
 for path in sorted(source.rglob('*')):
  if not path.is_file():continue
  relative=path.relative_to(source);copy=target/relative;copy.parent.mkdir(parents=True,exist_ok=True);data=path.read_bytes();copy.write_bytes(data);assert hashlib.sha256(copy.read_bytes()).digest()==hashlib.sha256(data).digest();files.append(dict(source=str(path),copy=str(copy.relative_to(out)),sha256=hashlib.sha256(data).hexdigest()))
for entry in d['replay_verified']:
 for name,hashkey in [('file','sha256'),('verification','verification_sha256')]:
  path=dest/'replay_directory'/entry[name];assert hashlib.sha256(path.read_bytes()).hexdigest()==entry[hashkey]
audit=dict(passed=True,files=len(files),histories=len(d['replay_verified']),checked_archive_and_verification_sha=2000,metrics=d['resource_sampled_max'],rejections=d['rpc_rejection_counts'],manifest=files);(out/'preservation-audit.json').write_text(json.dumps(audit,indent=2)+'\n');print(json.dumps({k:v for k,v in audit.items() if k!='manifest'},indent=2))
p=Path('/home/wzt/ArenaServer/.cache/64day-progress.json');state=json.loads(p.read_text());a=state['active_work'];a['current_count1000'].update(status='passed',live=False,evidence=str(out/'evidence.json'),preservation=str(out/'preservation-audit.json'),progress=None,completed=1000,p99_ms=d['latency']['p99_ms'],max_ms=d['latency']['max_ms'],applied_controls=4000,duplicates_preserved=2000,lost_controls=0,double_applied=0,old_epoch_admin_attempts=1000,old_epoch_admin_rejected=1000,native_and_independent_replay_histories=1000,source_and_binary_stable=True,parent_fd='5to5',forced_kills=0,remaining_pids=[]);a['day34_remaining']=['fresh12phasefaultmatrixafterlatestcode','full90restart6000tick540s','completeordinary1068 regression','finaldiffreview/commit/push/Mainintegration/graphsync'];state['updated_unix_ns']=time.time_ns();p.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n')
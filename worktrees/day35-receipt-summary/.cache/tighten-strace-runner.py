from pathlib import Path
import ast,hashlib,json
c=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observability/bridge-sync-trace-f0ba');p=c/'trace-once.py';s=p.read_text()
old="files.append({'file':str(p),'sha':sha(p),'tid':tid,'natural_exit0':natural})"
new="files.append({'file':str(p),'sha':sha(p),'tid':tid,'natural_exit0':natural,'observed_identities':[x for x in observed.values() if x['pid']==tid]})"
assert s.count(old)==1;s=s.replace(old,new,1)
needle="analysis=parse_traces(state);e['sync_calls']=analysis['total_calls'];offsets="
replacement="""owner_rows=[fields(line,'OWNERS_BARRIER ') for line in log.splitlines() if line.startswith('OWNERS_BARRIER ')];assert len(owner_rows)==2
 for row in owner_rows:assert row['proven']==row['authority_wal_closed']==row['archive_closed']==1 and row['controller_pending']==row['store_pending']==0
 e['owners_barriers']=owner_rows
 analysis=parse_traces(state);e['sync_calls']=analysis['total_calls'];offsets="""
assert s.count(needle)==1;s=s.replace(needle,replacement,1);ast.parse(s);p.write_text(s)
sha=lambda q:hashlib.sha256(q.read_bytes()).hexdigest();plan=json.loads((c/'plan.json').read_text());plan['runner']['sha']=sha(p);(c/'plan.json').write_text(json.dumps(plan,indent=2)+'\n');print(json.dumps({'state':'CACHE_ONLY_READY_NO_NATIVE','runner_sha':sha(p),'plan_sha':sha(c/'plan.json'),'runner_lines':len(s.splitlines())},indent=2))